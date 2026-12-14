# Decision changelog

Companion to the decision register in section 2 of
[`multi-tenant-implementation-plan.md`](multi-tenant-implementation-plan.md).

The register says what each decision **is**. This file says what it **was**, and
why it changed. Kept separate so the plan stays readable for humans.

**Why bother:** a current-state table cannot record a rejected alternative, so
nothing stops the same argument being had again in three months by a different
person or agent. Every entry below is an argument that has already been
resolved. If you want to reopen one, read its entry first and say what new
information you have.

**How to add one:** newest at the top. Record the register ID, the date, the old
position, the new position, and what actually changed the answer. Never edit a
past entry — add a new one. If a decision reverts to a previous position, that is
a new entry too.

---

## 2026-12-14 — A50 revised: Google Cloud Storage instead of Cloudflare R2

**Was:** (the entry below, the same day) one Cloudflare R2 bucket per
environment, reached with an R2 access key in the app's settings; browser
uploads through presigned PUT links, large files in S3 multipart parts; a bucket
rule blocking deletes on `t/*/v/`; `tenants.file_store` `drive` or `r2`. The R2
store (`backend/storage/objects.py` on boto3) merged as #254. Google Cloud
Storage had been set aside "for now" on an estimate of "$9 against $1 a month
today".

**Now:** one Google Cloud Storage bucket per environment, in `us-east1` beside
Cloud Run. The app reaches it as its own Cloud Run service identity, with no
access key: it signs download links through Google's signing API and starts
resumable upload sessions that the browser sends to. That identity may create
and read objects but not delete them, and Cloud Storage needs delete permission
to overwrite, so every key is written once; soft delete keeps anything deleted
restorable for 30 days, in place of R2's rule. Copies are checked against the
MD5 Cloud Storage records for each object, whatever its size (each is written
in one upload, never composed). `file_store`
becomes `drive` or `bucket` (migration 0062), so a later change of provider
needs no schema change. The privacy policy says Google Cloud, not Cloudflare.

**Why:** Fabio, 14 Dec 2026, after measuring. The earlier estimate used the cost
comparison's planning budget of 60 GB downloaded a month. PostHog's
`file_transfer` events show 0.17 GB in November and 0.23 GB from 1 to 14
December, both offices together, and Cloud Run sent 0.57 GB to the internet in
the 30 days to 14 December. Cloud Storage's free tier includes 100 GB of
downloads a month from `us-east1` (Google's free-tier page, read 14 Dec 2026),
so downloads cost nothing on either, and storage is $0.020 a GB-month against
R2's $0.015: about $1.90 against $1.35 a month at 100 GB. With the cost even,
Google wins on simplicity: no key to keep or rotate (R2 seemed to offer no key
without delete), deleted files restorable, one provider and one bill.
Rejected: staying on R2 (its free downloads matter only past about 100 GB a
month, some 500 times today's volume; worth revisiting then), and reaching Cloud
Storage through its S3-compatible API with HMAC keys to keep the R2 code (that
brings keys back). Moving later stays cheap: the database is the file list,
object keys and `file_store` name no provider, the R2 store is in git history
(#254), and copying out costs $0.12 a GB past the free 100 GB a month.

## 2026-12-14 — A50 (revising A04, A10, A11, A25, A31, A34, A45, A46): project files move from Drive to Cloudflare R2

**Was:** each office's files lived in its own Google Drive, and Drive was the
file database: pages listed stage folders live (A10), versions, sections,
hidden and archived files came from names and folders (A25), the app read with
a service identity and wrote through the office's `drive.file` grant (A04), so
staff could change only files the app had made (A31, A34). Uploads went to
Drive (100 MB a file) and downloads streamed through Cloud Run (A11). Hosting
originals ourselves was explicitly deferred: offices paid for their own Drive
capacity, and the plan held that ownership, the Drive workflow and avoided
storage cost outweighed the downsides (section 15).

**Now:** one Cloudflare R2 bucket per environment holds every office's files,
kept apart by tenant ID in the object key; the database holds the file list
(`file_sections`, `files`, `file_versions`, `file_comparisons`). Uploads and
downloads go between the browser and R2 through presigned links, at most 500 MB
a file, large ones in parts so they resume; staff change every file. Hiding and
archiving set a date on the file's row; nothing is deleted, as before.
"Ocultar do cliente" now hides from clients only (staff still see the file),
and a new "Arquivar" takes a file off the page for everyone; before-and-after
pairs keep their title and labels in a row, not in names. Share
links keep the versions picked (A37 unchanged). Offices switch one at a time, each in one
planned evening after a migration command has copied and checked every file;
no double write. Unio never changes anything already in an office's Drive;
for a few days after each switch a job copies new files and versions into it,
as the way back, then stops. A bucket rule blocks deleting files for a
period, set up with the bucket before the first switch. An upload's size is
checked when it finishes, its SHA-256 when its thumbnail is made, so the server
never pulls a whole file just to check it.

**Why:** Fabio, 9 Dec 2026. With two offices using it, three problems outweighed
Drive's advantages: people didn't know whether to work in the site or in the
Drive folder; the same drawings sat in their working folders and again in the
Unio folders; and the copies cluttered Drive search and used their Google
storage. R2 costs close to nothing at today's size and charges nothing for
downloads. Rejected along the way: writing to both stores during a transition
(with two offices close to the team, a short planned switch is simpler than
keeping both in step), a bucket per office (the tenant prefix is enough, and a
prefix can be copied out later), one folder table of any depth (sections stay
one level; the migration flags deeper folders), a single "hidden or archived"
state (they mean different things and a file can be both), links that always
serve a file's latest version (A37's suppliers get the version they were sent),
an R2-to-Drive backup that also mirrors renames and moves (Google lets the app
change only files it created; a few days' safety net doesn't need it), the
backup as an office-facing feature now (a future idea instead), converting Google
Docs formats during the copy (skipped and reported instead), and cleaning up
the office's Drive folder afterwards (it stays as it is), and Google Cloud
Storage instead of R2 (Fabio, 14 Dec 2026: "R2 for now"; GCS would sign links
with Cloud Run's own identity, so no keys to keep, and has undelete built in,
but charges $0.12 a GB downloaded, about $9 against $1 a month today and $56
against $15 at 25 offices; the storage layer sits behind one interface, so
moving later stays one pull request). Schema approved by
Fabio on 14 Dec 2026, the same day he settled LGPD: no office needs a
particular region, so Cloudflare is named in the privacy policy like Google
Cloud and PostHog.

---

## 2026-12-02 — A42: a proposal's location and area, and archiving proposals

**Was:** a proposal named only the client; the Propostas tab listed every
proposal under "Ativas", "Aceitas" or "Recusadas" for good, and "Recusada" was
the only way to put one away, which also says the client declined.

**Now:** a proposal may name the work's location and area (both optional,
prefilled from the project's details), one line under the client's name.
"Arquivar" puts any proposal under "Arquivadas (n)" without changing its
outcome; one not accepted is offline for clients until "Desarquivar".

**Why:** Fabio, 2 Dec 2026: offices write the place and the metragem in their
proposals, and old proposals clutter the tab whether or not they were declined.
Asked whether archiving should be a separate outcome or just out of sight, he
chose separate from "Recusada"; taking the link offline was his suggestion, for
proposals that never got an answer.

## 2026-11-29 — A42, A46, A49: proposals, before-and-after and comments for every office

**Was:** each was behind its own feature (A40), off until the operator dashboard
switched it on for an office. Without `proposals` there was no Propostas tab, no
proposal buttons on the proposal page and no "Dados para propostas", and the
proposal API answered `feature_off`. Without `before_after` a comparison's two
images were plain files, a stage kept its drop areas and had no "+" card, the
portfolio had no "Antes e depois", and a portfolio pair already made showed as
two photos. Without `comments` nothing of them showed, the API refused them, and
a public page's list of files was kept in the browser for two minutes (A10).

**Now:** every office has all three; nothing to switch on. The `Feature` enum
loses `proposals`, `before_after` and `comments`, and the operator dashboard's
"Funções em teste" lists only the ones left. What the "on" state did is what
every office gets: the "+" card in place of the drop areas (a stage whose folder
can't be read keeps its drop area), and a page's list of files, which carries
its comments, never kept in the browser, so a file added in Drive shows at once
for everyone (A10). A tenant row still naming one of the three is ignored, as
A40 says, so no migration.

**Why:** Fabio, 29 Nov 2026 ("we might be ready to remove some things from behind
feature flags"), chose these three to come out from behind their flags.
`project_members`, `cover_band` and `whatsapp_updates` stay behind theirs.

---

## 2026-11-29 — A47: the sign-up box folds on phones; "Inscrever-se"; no "do Unio"

**Was:** the "Receber atualizações" box was always open; its button said
"Assinar"; the WhatsApp intro said "Receba uma mensagem do Unio pelo WhatsApp
quando houver arquivos novos, mudança de etapa ou reunião marcada.", naming
Unio for Meta's opt-in rules (the entry below).

**Now:** on a phone the box starts folded, every visit, and its title opens it.
The button says "Inscrever-se". The intros say "Inscreva-se para receber
atualizações sobre seu projeto pelo WhatsApp. Não enviaremos spam." (and "…por
e-mail…").

**Why:** Fabio, 29 Nov 2026: on a phone the box sits between the meeting and
the files; "Assinar" can read as a paid subscription; and clients know the
office, not Unio, so the name confused more than it explained. Accepted: the
sign-up no longer names the sender; "pelo WhatsApp" stays, and the welcome
message that follows at once names the project and the office.

---

## 2026-11-29 — A47: one "Receber atualizações" box, WhatsApp first

**Was:** the client's page had two boxes, "Atualizações por e-mail" and, in
offices with WhatsApp, "Atualizações pelo WhatsApp" after it.

**Now:** one box, "Receber atualizações", with a WhatsApp / E-mail switch,
WhatsApp chosen first. Each keeps what was typed when the client switches, and a
client can sign up for both. Offices without WhatsApp show the email form alone,
under the same title. The WhatsApp form loses its consent line ("Ao assinar, você
concorda em receber mensagens automáticas do Unio pelo WhatsApp… responda
SAIR"): its intro says "Receba uma mensagem do Unio pelo WhatsApp quando…",
which keeps what Meta asks of an opt-in (that it is WhatsApp, and from whom), and
the welcome and every update say how to stop.

**Why:** Fabio, 29 Nov 2026: two near-identical boxes in a row took room and
left clients wondering whether to fill in both; WhatsApp first because it's what
clients use most.

---

## 2026-11-26 — A48: reminders reworded for Meta, no "responda SAIR", a map for meetings with a place

**Was:** two reminder templates, "Olá! Lembrete da reunião {{1}} do projeto
{{2}}, do {{3}}: {{4}}." and "…começa às {{4}}.", each with the updates' footer;
a meeting's place showed only in the email ("Local: …").

**Now:** "Olá! Este é um lembrete da reunião {{1}} do projeto {{2}}, de {{3}},
marcada para {{4}}. Os detalhes estão na página do projeto." and "Olá! A reunião
{{1}} do projeto {{2}}, de {{3}}, começa às {{4}}. Use o botão abaixo para
entrar.", without the footer. A day's reminder for a meeting with a place uses a
third template, `unio_lembrete_local` ("…marcada para {{4}}, em {{5}}…"), whose
"Ver no mapa" opens Google Maps searching the place as the office typed it; the
email gets the same link.

**Why:** Meta refused the day's text (a variable at its end, two separated by
": ", four variables in seven words). Fabio, 26 Nov 2026: "de" rather than "do
{{3}}", the footer on the welcome and updates only (A47), and a map for
meetings with a location. A template's buttons are fixed, so the map needs its
own template. The search uses the place as typed: an address finds it, "Sala 2"
does not, which was accepted.

---

## 2026-11-26 — A47: the WhatsApp texts reworded for Meta; "responda SAIR" on the welcome and updates

**Was:** the update read "Olá! Você tem novidades no projeto {{project}}, do
{{office}}: {{news}}.", the question "Olá! O {{office}} cadastrou…", and every
message was to say how to stop.

**Now:** "Olá! O projeto {{project}}, de {{office}}, foi atualizado. O que
mudou: {{news}}. Confira os detalhes na página do projeto."; the welcome
"Olá! Cadastro confirmado: você vai receber aqui as atualizações do projeto
{{project}}, de {{office}}, sobre arquivos, etapas e reuniões."; the question
"Olá! {{office}} cadastrou este número para receber as atualizações do projeto
{{project}} pelo WhatsApp. Confirma que deseja receber?". The templates are
`unio_projeto_atualizado`, `unio_projeto_atualizado_reuniao`,
`unio_cadastro_confirmado` and `unio_confirmar_cadastro`. The footer "Para não
receber mais estas mensagens, responda SAIR." goes on the welcome and the
updates only.

**Why:** creating the templates (26 Nov 2026), Meta refused a body ending in a
variable or with two variables separated only by punctuation, which the update
had. The other wording and the footer's place are Fabio's, the same day: the
welcome and the updates are what a client gets most, where a way out heads off
blocks and reports; the question has its "Não quero". Replying SAIR works on any
message. A first rewording ("Olá! Você tem novidades no projeto…",
the welcome and the question nearly as before) passed those rules, but Meta's
automatic check put all four in Marketing, about 9× the price and capped per
person, though they are notices of the client's own project. Reworded after
Meta's Utility examples (an update to a subscribed service, an opt-in
confirmed) under new names, so each is reviewed afresh.

---

## 2026-11-21 — A31: hidden files go into an `_arquivados` folder, names unchanged

**Was:** "Ocultar do cliente" renamed every version of a file with a leading
`_` where it was (`_Planta.pdf`), and "Ocultar seção" renamed the section's
folder the same way. Stage folders in Drive filled up with `_`-names among the
files the client sees.

**Now:** a hidden file (every version), a hidden comparison (both sides) or a
hidden section moves into an `_arquivados` folder inside the folder it was in,
its name unchanged; the folder is made the first time. Files hidden before stay
as they were.

**Why:** Fabio asked for it (19 Nov 2026): the folders stay tidy, and a hidden
file keeps its own name, easy to find and put back by hand. Considered and
left: one central archive per stage or project (the file would lose where it
was); `_ocultos`, to match the button (Fabio chose `_arquivados`, though
"arquivar" also names archiving a project); moving the files hidden before
(Fabio: from now on only).

## 2026-11-20 — A34: a card's picture is not draggable; drop areas take files from the computer only

**Was:** a file card was draggable to move it, but its preview picture was too,
and the drop areas uploaded any drag that carried files. Grabbed by its
picture, a card was dragged as an image ("thumb", the 480 px preview), which
the stage uploaded as "thumb.png" while the card also moved (Alinea, Nov 2026).

**Now:** card previews are not draggable, so a drag is always the card's; the
drop areas upload only files from the computer, never a drag begun on the page.

**Why:** a bug, not a change of mind. Considered and left: telling a drop from
the computer by its data types alone (a picture from the page carries a link
and HTML besides the file); an image dragged from another website carries the
same, and staff may mean to upload it.

## 2026-11-17 — A25: staff rename a file from the site

**Was:** a file could not be renamed on the site; staff renamed it in Drive,
and a document's versions only stayed one if each was renamed the same way.
Sections and comparisons could already be renamed.

**Now:** "Renomear" in a file's "⋯" renames every version of its document
together, keeping each one's `vN` and the extension, when the app may rename
all of them (drive.file); names that would join another document (another
document's, one ending in a version or in "(antes)"/"(depois)") are refused.

**Why:** Fabio asked for it (17 Nov 2026). Versions are grouped by name (A25),
so renaming one file alone would split the document; the comparison's edit
already renamed every version of a side this way. Editing the extension was
left out: a new extension is a different kind of file, and the version check
on uploads compares extensions.

## 2026-11-12 — A45: on an address Unio shares with an office, the office's page

**Was:** `/` on Unio's own address (the operator host) always showed Unio's
home, before the office was even looked up. On staging the one address,
`staging.myunio.app`, is both the operator host and the test office's, so the
portfolio and the office's card could never be seen there.

**Now:** the question at `/` is whether the address is an office's, not whether
it is Unio's: an address that resolves to an office shows that office's card or
portfolio; an address no office owns keeps Unio's home. In production nothing
changes, since no office owns `myunio.app`; on staging the test office's page
shows. Unio's home still shows whenever the lookup fails.

**Why:** Fabio, 12 Nov 2026: "there's no way to see the portfolio in staging
now?"

## 2026-11-11 — A49: who removes a comment

**Was:** any of the office's staff, owner or member, removed any comment;
clients couldn't remove theirs, even one sent by mistake.

**Now:** an owner removes any comment (a client's spam, anyone's mistake); a
member removes only their own. A client removes their own, from the device they
posted it on: posting hands the page a signed receipt for that comment, kept on
the device, and removing shows it. No account, so no other way to tell the
client is the same person; from another device, or after clearing the site's
data, they ask the office.

**Why:** Fabio, 11 Nov 2026, asked whether "admins" could remove anyone's
comments; offered tighter rules, he chose both: members limited to their own,
and clients able to take back theirs.

## 2026-11-11 — A45: the portfolio for every office; the tab says less

**Was:** the portfolio was behind the `portfolio` feature (A40): an office had
the Portfólio tab, and its address could show the portfolio, only after the
operator switched it on. The tab opened with a paragraph explaining the page
("Uma página com os projetos do escritório, no endereço …"), the publishing
switch had a line under it saying what the address showed in each state, the
format cards carried a full sentence each, and an empty section said it "enters
the portfolio's menu once it has photos".

**Now:** every office has the tab; nothing to switch on. A portfolio starts
unpublished: the switch alone decides whether the address shows it, which is
what the feature's "off" state did. The `Feature`
enum loses `portfolio`; a tenant row still naming it is ignored, as A40 says, so
no migration. The tab's copy is shorter: no lead paragraph, no line under the
switch, the switch itself naming the address ("Mostrar portfólio do escritório no
endereço alinea.myunio.app"), one short line per format, and the empty-section
text says the section only shows once it has a photo or a project.

**Why:** Fabio, 11 Nov 2026: "Remove portfolio from feature flags, it should be
available to all offices now (default off)", with the copy trims in the same
message. The feature flag had done its job: the portfolio was tried on the test
offices and is the shape he wants.

**Also:** while the portfolio is unpublished, the office's address no longer
shows Unio's home (a visitor typed the office's address and met our product's
page) but a card of the office: its logo or name, the ways to reach it and its
networks where saved, and "Acesso da equipe". Set aside: a redirect to the
office's own website (a new setting, and most offices come for the portfolio
because they have no site) and a redirect to the painel sign-in (a login the
office's clients can't use). Unio's home still shows there when the office can't
be read, so the address always answers.

## 2026-11-10 — A48: meeting reminders; A12's windows and A47's resend become settings

**Was:** clients heard of a meeting only when it was scheduled or changed, in
that batch's email or WhatsApp message. The quiet period and the maximum hold
were fixed in the code at 45 minutes and 2 hours (A12 said "configurable per
office", never built), as was the 3 days before an unanswered WhatsApp question
is asked again (A47), and every kind of news went by WhatsApp.

**Now:** reminders by email and WhatsApp on the meeting's day at 8:30, at 18:00
the evening before for a meeting starting before 9:30, and 30 minutes before a
video meeting with an "Entrar na reunião" button. These times, the batching
windows, the resend wait and which news goes by WhatsApp are one Unio-wide
setting in the operator dashboard's "Configurações" → "Avisos".

**Why:** Fabio asked for reminders (9 Nov 2026): 8:30 for both kinds, plus 30
minutes before for video. "Before 8:30 → evening before" was Claude's, widened
to "less than an hour after 8:30" while building: the pass runs every 10
minutes, so a meeting at 8:40 would otherwise be reminded at its start or after
it. Fabio asked for the times to be changeable from the admin panel without
Meta's approval, which covers only the templates' fixed text. Unio-wide, not
per office: one place to tune during the pilot; per office can follow.

---

## 2026-11-10 — A49: comments on files and stages

**Was:** comments and approvals were explicitly deferred from the pilot (plan
section 2, "Explicitly deferred"), and clients have no accounts (A06).

**Now:** clients and staff comment on each stage and each file, behind the
`comments` feature (A40). A client signs with a name remembered on their
device, nothing more; everyone who can open the page sees the whole
conversation. A client's comment emails the project's team (or every staff
account); a staff comment reaches the client through the update email (A32)
and the updates panel. Approvals stay deferred.

**Why:** Fabio, 10 Nov 2026: "we need to allow comments on files and on
stages". Asked how a client signs, he chose a name only, over a name and email
or a link sent to an address on the project's list: the simplest for clients.
Their replies still reach them, through the project's update emails. A comment
stays with a file by its identity in storage rather than by its name, so a new
version, a rename or a move made on the site keeps the conversation.

## 2026-11-10 — A21, A45: a CDN for published portfolio photos; a work's images fit the screen

**Was:** every portfolio photo was fetched through the app, which made three calls
to Drive for each (about 0.7 s, up to 1.6 s, measured on Alinea's page), and was
kept five minutes by the visitor's browser only. Grid tiles about 440 px wide
fetched 960 px images. In Mosaico, a work of one image (most of them since
pieces became single images, 9 Nov) showed it the full width of the page, at
twice the screen's height on a laptop.

**Now:** Cloud CDN on the load balancer keeps published photos a day
(`s-maxage`), the browser an hour; a 480 px size joins the two others, offered
as a `srcset`; on a desktop a work's images are capped at 72% of the screen's
width or 1100 px and 82% of its height.

**Why:** almost all the waiting was the app reaching Drive, not the download, so
smaller images alone would not fix it. A CDN costs about what plain outbound
transfer does (it replaces it for cached content; lookups are $0.0075 per
10,000), so no added cost to speak of. Considered and left: keeping our own small
copy of each photo, the fastest even for a first visitor, but a second store
beside Drive (A10); and remembering Drive's thumbnail links, which expire. The
cost of the CDN: a photo removed, or a portfolio unpublished, can still be
served from it for up to a day, at an address no longer linked anywhere (Fabio
accepted, 10 Nov 2026). Purging the CDN on removal can come if that matters.

## 2026-11-10 — A45: joining portfolio pieces asks before it discards their words

**Was:** "Agrupar em projeto", "Adicionar a…" and dropping a piece in the middle
of another joined them at once. The target keeps its own title, place, year,
description, sheet and credits; the words the others had for those went with
them, silently and for good.

**Now:** when joining would discard any of the others' words, a confirmation
names them ("Serão descartados o título de “Loja Centro”.") and starts on
Cancelar. Joining pieces whose words simply move to the target still happens at
once. What the server keeps is unchanged.

**Why:** the overnight audit (issue #210) found that a drop a little off a
tile's edge merged two works irreversibly, deleting the dragged one's texts.

## 2026-11-10 — A23, A33: Alinea's primary address is `alinea.myunio.app` (changed 25 Oct 2026, recorded now)

**Was:** Alinea was served on its own domain, `alineaarquitetos.com`, as the one
exception to `{office}.myunio.app` (A23, A33).

**Now:** since 25 Oct 2026 Alinea's primary address is `alinea.myunio.app`, the
shape every office has (A21). `alineaarquitetos.com` and `www.` stay its addresses
and redirect there, except the `/` home page, which every address shows. Its
emails still send from `alineaarquitetos.com` (A32).

**Why:** Fabio's call on 25 Oct 2026. The change was made and recorded in
`docs/infrastructure.md` then (commit c5174b2, "Share links: …", which notes
"Production's main address"), but the register rows were not updated; the
overnight audit of 10 Nov 2026 (issue #210) found the drift. A12's "configurable
per office" was corrected in the same change to the pilot's fixed timings (the per-office
setting was already recorded as deferred in section 24), and A33's "hosting region
is still open" to `us-east1` (A16): corrections, not changes.

## 2026-11-10 — A30: the one-release shims of independent stages removed

**Was:** when stages became independent (23 Oct 2026, section 10), the previous
`POST /api/projects/{id}/progress` route and the `current_position` and
`current_stage_title` fields of the project list and the page kept working "for
one release", for a tab still running the previous build during a deploy (A30).

**Now:** they are gone. A30 itself is unchanged: an API change stays compatible
with the previous release only.

**Why:** many releases have passed, so no open tab can still run that build, and
the staff app had stopped reading the fields (only test fixtures still set them).
Issue #210 ("Rigidity") listed them as dead code; Fabio's rule while every
office's data is test data is no compatibility shims. The database column
`projects.current_position` is not part of this: a separate pull request drops
it with a migration. `POST /api/projects/{id}/publish` stays: A35 keeps it, unused, for
when drafts return.

## 2026-11-10 — A46: with comparisons on, the whole stage takes dropped files

**Was:** with `before_after` on, a stage and each section showed both the "+"
card and their drop area ("Solte arquivos aqui ou escolha no computador"), two
ways to add files side by side.

**Now:** with the feature on, the drop areas go. Files dropped anywhere on a
stage or a section upload there (the section, not its stage, when dropped on
it), the place outlined while they are over it; the "+" card's "Enviar
arquivos" opens the same chooser. Switched off, the page keeps its drop areas
and has no "+" card, as before.

**Why:** Fabio, looking at the "+" card: the drop area repeated it, and the
whole stage being droppable is simpler. The drop area's note (the Drive folder,
the size limit) no longer shows; a file over the limit still fails with its
message.

---

## 2026-11-10 — A45: the office's networks at the top of the page as well as in the footer

**Was:** the office's social profiles showed only in the footer, as plain names
under "Redes".

**Now:** they also show at the top of the page, after the sections (Projetos,
Escritório, Contato), each as its mark in the text's muted grey, named for
screen readers, where the header has room for them (wider than 820 px: a laptop
or a tablet on its side; narrower, the footer alone carries them). In the footer
each has its mark and its name, in the page's ink.

**Why:** Fabio, 4 Nov 2026: "make social still subtle but more prominent". The
marks are Simple Icons' paths drawn inline, so nothing is fetched from elsewhere
and the page's policy stays strict. The cut at 820 px rather than at phones
(540 px) came from review on 10 Nov 2026: between the two widths seven networks
beside the logo and the sections overflow the header, which does not wrap.

---

## 2026-11-10 — A47: a choice made after SAIR counts for its project only

**Was:** signing up again on a project page, or tapping "Quero receber", lifted
a number's SAIR for every project of every office.

**Now:** SAIR stays in force everywhere except the project the client chose
again, dated by when they chose it. The shared SAIR list keeps only the date of
the latest SAIR; each project's number keeps the date of its latest choice.

**Why:** a page sign-up needs no confirmation from the number (as with email,
A32), so anyone with a page's link could type a number that had replied SAIR and
restart messages from every office's projects. Found in the review of PR #184.

---

## 2026-11-09 — A47: the WhatsApp texts after Fabio's answers


**Was:** an update linked the page at the end of its text, listed the first
three stages that changed and "e mais N etapas", and dated meetings "12/11 às
14h". A number staff added got the "Quero receber" question once; with no
answer, nothing more was sent. The automatic reply pointed to the project page.

**Now:** the update starts "Olá! Você tem novidades no projeto…", lists every
stage, dates meetings "quinta, 12/11, às 14:00", and links the page through an
"Abrir o projeto" button, plus "Adicionar à agenda" when a meeting was scheduled
or changed. An unanswered question goes once more after 3 days. The automatic
reply gives the office's contacts.

**Why:** Fabio's answers to the questions in the partners' review document
(9 Nov 2026). Updates can't go without the client's yes, so an unanswered
question would otherwise leave the client without them for good; one resend, not
more, because repeated messages lead to blocks, and blocks cost the number.

## 2026-11-09 — A45: the image is the atom; the tab in sections by type; one dialog per drop

**Was:** the portfolio was a list of works. Each work needed a title and was
created one at a time, from a project or from nothing, and its photos were
uploaded into it afterwards. Its type was one of the site's project types or
none, chosen in its editor; the public menu listed the types present in the
dashboard's order. Up to 60 works of 30 photos.

**Now:** every image is a piece of the portfolio, on its own or inside a
project; a project is a piece of several images. Nothing needs a title. The
Portfólio tab is laid out as the project page's file manager: one section per
type, in the office's order, each with its drop area and, inside, its projects
then its loose photos; "Nova seção" adds a type of the office's own
(`portfolio_sections`), and the public menu follows the sections and their
order. Every drop opens one dialog (captions, a type for all, loose / new
project / existing project, all optional). Selected pieces are grouped into a
project, added to one, moved to another section, or ungrouped, from a bar at the
bottom. Up to 3000 pieces, 100 images in a project. A "Compartilhar" button
copies the portfolio's address or a section's (`/?tipo=…`).

**Why:** Fabio (5 and 9 Nov 2026): "the idea is to facilitate uploading, so
that a person doesn't have to create many projects and individually upload
photos into one", with social-media imagery "tied from a project" alongside
finished-project photos. Settled in a working mockup that compared four tab
layouts: (A) one grid where a project is a tile with several photos, as
Instagram treats a carousel; (B) a tray of loose photos beside a list of
projects, as Lightroom, rejected because it loses the one manual order of the
public page; (C) projects as folders in one grid, rejected because the public
page has no folders; (D) sections by type as the project page's stages, chosen
because it is what staff already know from the project page and the sections
teach what types exist. Also compared were three upload behaviours: straight
into the grid, arriving selected with the bar open, and a review dialog; Fabio
chose the dialog for every drop, one photo included ("one behaviour for every
drop"). A separate "Projetos" tab was the fallback if a mixed grid proved
unclear; it did not. The section's link keeps `?tipo=` rather than a `#`
because the page draws the filtered version on the server (a `#` is the
browser's mark for a place further down the same page). Office-owned types come
now rather than later because "Nova seção" is part of the layout.

---

## 2026-11-05 — A46: comparisons behind the `before_after` feature

**Was:** before-and-after comparisons were on for every office as soon as they
merged.

**Now:** they are a feature switched on per office from the operator dashboard
(A40), off by default. Switched off, a pair of images is two plain files and
nothing offers to make one.

**Why:** Fabio asked for it while reviewing (5 Nov 2026), so his partners can try
it on staging and main before every office gets it, as with the other new work.

## 2026-11-05 — A46: a portfolio work's comparisons are kept in the database

**Was:** comparisons came only from file names in a project's Drive folders.

**Now:** a portfolio work (A45) has comparisons too, kept as a reference from
its "before" photo to its "after" photo plus the two labels (migration 0052).

**Why not names here:** a portfolio's photos are copies the app names itself
(`foto-<id>.jpg`) and lists from its own rows, never from Drive, so there is no
name for staff to read or write; a column on the row is the portfolio's own way
of keeping a photo's facts (its order, size). Fabio asked for comparisons in
portfolio works (5 Nov 2026); the schema change is his to approve.

## 2026-11-05 — A46: before-and-after comparisons, paired by name

**Was:** no comparisons. Two related images ("antes" and "depois") showed as two
unrelated files.

**Now:** two images of one folder named `Título (antes).jpg` and `Título
(depois).jpg` (a label after a dash: `(antes - Projeto)`) are one comparison,
shown as one card that opens on a slider. Uploaded from the "+" card's
"Comparação antes e depois", or named so in Drive.

**Why names, not a table:** Fabio asked for a way to upload a before and an
after image and slide between them (5 Nov 2026), and chose pairing by name.
The page already works out versions from names and stores nothing about files
(A25, A10); a table of pairs would be the first stored fact about files, would
need a migration, and would go stale when a file is moved, renamed or deleted
in Drive. Names keep working for files put straight into Drive, and a wrong
pair is fixed the way a wrong version is: by renaming. Labels went into the
names for the same reason (Fabio, 5 Nov 2026), so changing one renames the
files, and only files the app made can be renamed (drive.file).

## 2026-11-05 — A45: no "Situação"; the editor is media beside words; a phone shows a profile grid

**Was:** a work had a status, "Concluído" or "Em andamento", drawn from its
project and shown last in its sheet on the public page, with a "Situação"
select in the editor. The editor ran down the page: photos, then the words,
then the videos. On a phone the home showed two covers across (Galeria) or a
single column (Mosaico), each cover with its title over it.

**Now:** no status anywhere: not asked, not drawn from the project, not shown
(the column stays in `portfolio_entries` until a migration drops it, which is
a schema change awaiting approval). The editor puts the photos and the videos
together on the left, taking most of the page, and the words in one panel on
the right, below them on a narrow screen; a "Ver no portfólio" button at the
top opens the work's public page in a new tab, and the tab's "Ver portfólio"
(or "Ver prévia") is a button at the top too. On a phone the page is a profile
as the networks show one: Galeria three square covers across with hairline
gaps, Mosaico two columns, and no titles over the covers.

**Why:** Fabio, 5 Nov 2026: "I don't think we need the 'situation' field, so
pls remove that"; "photos and videos input should be near each other … and
they should be before the text. Either that or they should both be on the left
column taking up most of the page (~70%) and the right 30% could be the box
with the text inputs" (the second taken: the media is what the portfolio is
made of, and the words beside it stay in view while photos are arranged);
"add a more prominent 'see portfolio' button at the top"; "make it a mosaic
and grid in mobile? See how instagram has a grid and vsco has a mosaic in
mobile". The titles leave the phone's covers because neither reference shows
any and three across leaves no room for one.

---

## 2026-11-05 — A45: the images are the portfolio's page; a work's words come after its photos

**Was:** the home opened on a full-width carousel of the first eight covers
with their type, title, place and year, then the office's opening text, then a
"Projetos" heading and a grid of covers each captioned with its title, type,
place and year. A work's page opened on its cover at two thirds of the screen,
with its sheet and text right under it and the other photos as small
thumbnails after them. In the painel a work's editor opened on eight text
fields, the photos below.

**Now:** the home is the grid, from the first screen: covers with thin gaps,
nothing written under them, a title shown over its cover under the pointer
(always on a phone); the opening text after the grid as "Escritório"; no
carousel. A work opens in a layer over the grid (its page fetched by
`portfolio.js`, the address following, the back button, × or Escape closing
it back to the same place in the grid), and that page is its photos large,
one at a time, in a track that slides from one to the next (arrows, the
keyboard or a swipe, with a count), the type, title, place and year over the
first, with the sheet, text and credits only after the photos under "Sobre o
projeto". The
editor is the photos first, then the title, with the rest folded under "Mais
informações".

**Why:** Fabio, 5 Nov 2026: "less text on the screen and focused pretty much
only on images", with two PDF portfolios (a full-bleed render per page, a small
title over it) and Rojkind's work grid (uniform covers, no captions, the types
as plain tabs) as the references, and "with the image focus it should make
creation very simple too". Chosen over its own page for the work ("opens
something where you can scroll through photos") so the grid stays where it
was; over always-visible titles (Fabio picked "only on hover"). The photos
slide one at a time rather than running down the page because, seeing the
first version, Fabio asked for "an arrow based horizontal scroll, or something
like instagram". The title is the one text a work needs, so it is the one text
asked for.

---

## 2026-11-05 — A24: archived projects can be found and unarchived in the painel

**Was:** the only way back from the archive was "Desfazer" on the toast right
after archiving. The painel didn't list archived projects, though the project
page and an error message told staff to unarchive them there.

**Now:** "Arquivados (n)" under the painel's groups, shown only when there are
any, opens the archived projects. An archived card's "⋯" offers only "Desarquivar
projeto", with no confirmation, and the project returns to the status it had
(`archived_from`, now in the project list). Declined proposals, archived too,
stay in the Propostas tab (A42).

**Why:** Fabio, 5 Nov 2026: "do we have no mechanism to unarchive projects?" A
filter or a page of its own would be more than a handful of archived projects
needs. No confirmation, as archiving it again is as easy.

---

## 2026-11-04 — A45: a work's sheet is a list of details, with the office's own labels

**Was:** a work's sheet had three fixed lines: area in m², status, and team, each
a column of `portfolio_entries`. A work drawn from a project copied its built
(else total) area and its lead architect into them.

**Now:** a work's sheet is a list of lines (`portfolio_details`), edited as a
project's details are (A27): the same built-in details, each once and typed, and
lines with a label of the office's own (up to 40 characters), text only (up to
200, room for a team's names), in the order added; the usual portfolio labels a
project's page lacks (Fotografia, Construtora, Marcenaria, Paisagismo,
Iluminação, Estrutura, Colaboradores, Fornecedores: ArchDaily's project sheets
list architects, area, year, photographs and manufacturers; office sites credit
the builder, woodwork, landscape and lighting) come ready-made in the menu. Status stays a fixed line, shown last. A work drawn from a project
starts with the project's details in their order, never its client or address,
with "Responsável" as the members' names where the office has them (A41). Each
existing work's area became its "Área construída" line and its team its
"Responsável" line (migration 0051).

**Why:** Fabio, 4 Nov 2026: "in the project edit menu for the portfolio, can't we
allow dynamic details like we do for the normal client facing project page";
asked whether the sheet should take the project page's list, the office's own
labels, or both, he chose both. The office's own labels are an exception, for
the portfolio only, to A27's "custom details are a later addition": a public
portfolio names things a project's page doesn't (photography, builder), and a
label typed per work costs nothing to keep.

---

## 2026-11-04 — A45: a portfolio format for material made for the social networks

**Was:** one layout: one landscape cover per work in a carousel, and a work's page
opening on its cover at two thirds of the screen with the title over a dark
shading. Every image was cropped to a landscape frame.

**Now:** the Portfólio tab chooses the portfolio's format, each with a small
drawing of its layout. "Galeria" is that layout. "Mosaico" shows each image in its own shape, square or upright, as the networks show
them: the works as a mosaic, a work's page as a grid of its images under its
title (a profile on the networks, not a column of posts), no carousel, hero or
shading. In "Galeria", an upright cover is no longer
cropped: it stands whole on a blurred copy of itself. Photos and posters record
their pixel size when added, so the page lays them out at their shape before they
load (a file added before, or one the server can't read, has none and takes its
shape as it loads). Still deferred: captions, posts as entries of their own with a
date and a link to the original, and bringing posts in from Instagram (see
`future-ideas.md`).

**Why:** Fabio, 4 Nov 2026: an office whose material is what it made for its
posts (square and 9:16, text and logos already on the image) looked wrong in a
layout built for architecture photography. Posts as entries of their own were
dropped because offices only make the media for their posts, not the text.

---

## 2026-11-03 — A24 and section 10: a new project starts with a stock cover, which clients see

**Was:** a project had no cover until staff uploaded one. The painel showed a
placeholder photo from a small bundled set (26 CC0 photos) meanwhile, and
**clients only ever saw a cover the architect uploaded**: the client page showed
no hero without one. "Trocar foto" opened the file picker and the cropper
straight away.

**Now:** at creation, a project gets one of the bundled photos (now 57: 14 of the 26
plus 43 Fabio chose, in a mixed order) as its real cover, stored in its `_capa` folder like an
upload, so clients see it too. Wherever staff choose a cover, a dialog offers an
upload or another bundled photo. "Remover foto" leaves the project without a
cover (no new photo is picked); the painel placeholder and the empty client hero
stay as they were for that case and for projects created before. The new
project's setup steps lose their cover step ("Passo 1 de 3" now): the project
already has one, changed later from the "⋯" or edit mode.

**Why:** Fabio, 3 Nov 2026: new projects should look finished from the start
instead of waiting for a photo. Asked whether clients should see the stock
photo or only the painel, he chose clients too; asked about removal, he chose
"no photo after removing"; he then added the choice of a bundled photo when
picking a cover. Storing the photo like an upload (rather than a reference to a
bundled file) keeps one cover path for the client page, its preview tags and
removal, with no schema change. The cover step went because showing the stock
photo there looked done, and showing an empty slot would hide a cover the
client already sees; Fabio, the same day, also noted an office may have no
photos at the start.

## 2026-11-03 — A44 (new), A27: types and stages edited from the operator dashboard

**Was:** the built-in project types, stages and their texts changed only through
a migration, and which stages each type lists was a table in the code
(`OFFERED_STAGES`). Office-defined types and stages were a later addition.

**Now:** Unio's operators edit them in the operator dashboard's new
"Configurações" tab: names and descriptions in both languages, which stages each
type lists and ticks, order, new types and stages, and hiding (no delete). The
one list still serves every office. Edits apply live, existing projects
included, after a red warning with how many projects change.

**Why:** Fabio, 3 Nov 2026: texts like Visualização's took a pull request and a
migration each time (three that night). Considered and set aside: per-office
lists (much bigger: every office would get its own copy); changes reaching only
new projects (each project would need its own copy, and a typo fix would never
reach existing ones); Portuguese only (offices may be set to English).

## 2026-11-03 — A27: Visualização's Documentação before Entrega Prévia

**Was:** Entrega Prévia, Documentação, Revisões, Entrega Final.

**Now:** Documentação, Entrega Prévia, Revisões, Entrega Final.

**Why:** Fabio asked for it, 3 Nov 2026.

## 2026-11-02 — A27: Visualização without Pós-Produção, all its stages ticked

**Was:** Visualização Arquitetônica had five stages of its own (Entrega Prévia,
Documentação, Revisões, Entrega Final, Pós-Produção) after Briefing, ticking all
but Revisões and Pós-Produção, with draft descriptions.

**Now:** no Pós-Produção stage. Its five (Briefing and its own four) are all
ticked, each described in the texts Alinea uses in its proposals.

**Why:** Fabio, the same night, with Alinea's texts for these services.

## 2026-11-02 — A42: a new proposal chooses its services first

**Was:** with the short creation form (same day), a new proposal had no stages,
so its services started from the office's services: the same list for every
proposal, whatever its type.

**Now:** right after "Nova proposta", a first step on the generator, "Serviços
da proposta", lists the type's stages with its usual ones ticked, and the
office's own by name. Those ticked become the services, one each, with the
office's text for a service of the same name, else the stage's description in
the type's words. Skipped, the type's usual stages that way.

**Why:** Fabio, the same night: proposals were all starting with the same
services. The short form had been agreed on the understanding that a proposal's
services would still start from its type's stages, and since services map 1:1
to the stages on acceptance, choosing them is the proposal's own setup step.

## 2026-11-02 — A24, A42: short creation form; an accepted proposal sets up its stages

**Was:** creation asked for name, client, type, stages and the client's emails,
for a project and a proposal alike. A proposal's services started from the
stages ticked at creation; acceptance only switched the status, the stages being
those from creation.

**Now:** creation asks only for name, client, type and address. A project's page
then opens setup steps (stages, description and details, cover, client's emails),
each skippable. A proposal has no stages while a proposal, and its services start
from the office's services. "Proposta aceita" opens the same setup steps, the
stages step starting from the services, one stage each: the built-in stage a
service's name loosely matches, else the office's own stage named as the service.
Nothing else is ticked; staff tick or untick any stage before it is made.

**Why:** Fabio, 1–2 Nov 2026, trying it locally: a long first form makes creating
look like work. After going back and forth (a stage is not necessarily a service,
nor a service a stage), he concluded that an accepted proposal's services map 1:1
to the project's stages, the setup step still letting staff change the selection.

**Alternatives rejected:**
- *On acceptance, rebuild the stages from the services automatically* (names
  and order, unmatched stages removed): it would drop stages that are no service,
  like Briefing.
- *Ticking the type's usual stages too*, or *leaving out services that match no
  stage*: considered the same day; Fabio settled on one stage per service.
- *Exact name matching*: offices word services freely ("Projeto Executivo de
  Arquitetura").

---

## 2026-11-02 — A27: a fifth project type, and each type lists only its stages

**Was:** four built-in types, all for building work, and 11 built-in stages; creation
listed every stage for every type, the type's usual ones ticked.

**Now:** a fifth type, Visualização Arquitetônica, with stages of its
own (Entrega Prévia, Documentação, Revisões, Entrega Final, Pós-Produção) after
the 11, Briefing shared. As a trial, each type lists only the stages that suit it,
its usual ones ticked, the rest behind "Mostrar todas as etapas".

**Why:** Fabio, 2 Nov 2026: a rendering studio's project never has
Compatibilização or Especificações; showing the building stages to it, or its
stages to an architecture project, is noise. The list per type is kept in the
code for the trial and moves to the reference tables if it stays.

Also 2 Nov 2026: **"Outro"**. Was: only built-in types; office-defined types a
later addition. Now: a project may be of type "Outro" with a name the office
types for that project (no list of the office's own types yet), listing every
stage with Briefing ticked. Why: an office whose work fits none of the five
types shouldn't have to pick a wrong one; a per-project name is the smallest
step, and a reusable list of the office's types can follow if they repeat.

---

## 2026-10-31 — A45: an office's address can show its portfolio at `/`

**Was:** `/` showed Unio's home on every address, an office's own included
(future ideas, "What an office's own address shows at its root"), and Unio's home
never touched the database.

**Now:** behind the `portfolio` feature, an office with a published portfolio
shows it at `/` on its own address. Unio's address, and every office without
the feature or without a published portfolio, keeps Unio's home. Looking the
office up from `/` falls back to the home on any failure, so the home still never
depends on the database.

**Why:** Fabio, 31 Oct 2026: "What if we created a portfolio page for the
address at the root? Let's do it to test", with works either uploaded or drawn
from existing projects with chosen images. Of the options in future ideas (a
redirect to the office's site, to the painel sign-in, or a simple page of its
own), this is the third, grown into a portfolio.

Later the same day Fabio asked for it to be "a little nicer": a logo for the dev
office, "a pretty carousel with name/type of project and some menu to access
projects of different types". Modelled on architecture offices' own sites (a
full-width carousel of covers, a menu of project types over the grid), works now
carry a project type, and the page gained one small script of its own for the
carousel's arrows; it was first drawn with no script at all.

On 1 Nov 2026 Fabio asked to "pull in more data from the projects", "add links
to social", make images smaller, "specially on smaller screens", and "allow
opening", and how to allow videos (someone makes architecture videos and
renderings for Instagram). A work drawn from a project now starts with its area,
status, year and lead architect, never its client or address, which the office
may not want public. Works also take photo credits and videos. Videos
were first links to YouTube, Vimeo or Instagram, played in those services'
players, so they would stream at those services' cost. Fabio rejected that the
same day: "if we're showing things we're storing in our storage or on google
drive then we don't wanna just have a youtube widget or vimeo widget". Videos
are now files in the office's storage like the photos, sent there by the
browser directly and streamed through the app in parts; each view's bytes pass
through Cloud Run, as clients' file downloads already do. They were first
played on the work's page itself, landscape ones large and 9:16 stories in a row;
Fabio found them "gigantic": "we can have just an icon or something and
miniatures and then show a modal with some arrows to cycle through media". So
a video is a thumbnail among the photos and plays only in the same full-screen
viewer, whose arrows go through photos and videos alike. The work's page then
had its cover filling the screen and its text at 19 px across 760 px, which
Fabio found too large (2 Nov 2026); it now takes the layout of architecture
offices' own project pages (Snøhetta's, Jacobsen's): the cover at about two
thirds of the screen, the sheet of facts beside the text in a reading measure.
The office's social profiles show in the footer. Photos on a work's page are now small and open large over the page.

---

## 2026-10-30 — A38, A43: operators can enter an office's painel

**Was:** the operator dashboard showed counts and health only: no file names,
project texts or client details, and no way into an office's painel.

**Now:** an operator can enter an office as its owner or a member for 1 hour,
through a hidden "Suporte Unio" account (A43), and then sees what that role
sees. The dashboard itself still shows counts and health only. Each entry is
audited. The app doesn't ask the office's permission or tell the office.

**Why:** Fabio needs to debug problems an office reports, and to check what
owners and members each see while building. He asks the owner first, outside
Unio. Section 5 already allowed operators "explicit audited support action
only". This is that action.

---

## 2026-10-30 — A42: a new proposal's services are the project's stages

**Was:** a new proposal listed every service the office offers (its presets, or
the built-in list), whatever stages were ticked when it was created; the
office's own stages named in the creation form never reached it.

**Now:** a new proposal starts from the stages ticked at creation, the office's
own included, in their order. Each takes the office's text for a service of the
same name, else the stage's description; an office's own stage starts blank. A
project without stages starts from the office's services, as before. The list
stays the proposal's own after that, and texts stay separate from the stage
descriptions on the client page.

**Why:** Fabio, 30 Oct 2026: the creation form asks for the stages, and the
proposal ignored them, custom ones included. Saving a proposal's edited texts into
the project's stages on acceptance was raised too and left as a possible
follow-up.

## 2026-10-29 — A42: an accepted proposal is fixed

**Was:** the generator saved new versions at any time, and an accepted
project's staff bar kept a "Proposta" link to it.

**Now:** once accepted, the proposal is shown but not saved again (the API
answers `proposal_accepted`), and the project's staff bar has no link to it.
Its PDF stays in the project's "Proposta" stage.

**Why:** Fabio, 29 Oct 2026: after acceptance the proposal is what the client
agreed to, so it shouldn't change.

## 2026-10-29 — A42, A24: a Propostas tab; acceptance makes the project; custom stages at creation

**Was:** "Nova proposta" beside "Novo projeto", proposals listed with the
projects (tagged), the generator with "Proposta aceita" and a link to the page,
declining by archiving from the project's menu, the accepted proposal as a row
in the project's details. Creation offered only built-in stages and ended with
a toast in the painel.

**Now:** a "Propostas" tab beside Projetos and Configurações, with "Nova
proposta" and the proposals as "Ativas", "Aceitas" and "Recusadas"; the
projects list leaves open ones out. The generator is for writing only, and
saving opens the proposal's page. That page has "Recusada" (archived while a
proposal, reopened from the tab) and "Proposta aceita", which asks "Criar o
projeto a partir desta proposta?": the same record becomes the project. The
accepted project's page shows the proposal as a first stage, "Proposta", with
its PDF. Creation also takes the office's own stages by name, and a new project
opens its page. Amounts are typed as currency.

**Why:** Fabio, 29 Oct 2026, trying it: a proposal is a different job from a
running project and gets in the way in the projects list; the generator's
accept button came before anything was written; and after creating something
the next step is always its page.

**Alternatives rejected:**
- *Choosing type and stages when accepting* (no folders for a proposal). Fabio
  chose to keep them at creation and only confirm on acceptance.
- *A new "declined" status.* Archiving while a proposal already means it and
  needs no database change.
- *Saving the PDF into a Drive stage folder on acceptance.* A drawn one follows
  later changes and writes nothing to Drive.

## 2026-10-28 — A42, A40: proposals behind a feature switched on per office

**Was:** proposals (A42) were planned for every office once merged.

**Now:** they are the `proposals` feature (A40), off until the operator
dashboard switches it on for an office. Without it the painel shows no "Nova
proposta", no "Proposta" in a card's menu or the staff bar and no "Dados para
propostas", and the proposal API answers `feature_off`. Client pages keep showing
proposals made while it was on, so a link already sent to a client still works.

**Why:** Fabio, 28 Oct 2026, once the feature switches merged: proposals should
reach staging and main without every office getting them, so his partners can
try them first.

## 2026-10-28 — A42: owners may update the office's details from a proposal

**Was:** saving a proposal only filled in the office details the office lacked;
changing ones already set was done in Configurações → Escritório.

**Now:** the empty ones are still filled in for anyone. When an owner saves a
proposal whose details differ from the office's, they are asked whether to update
the office too ("Atualizar escritório" / "Só nesta proposta"). Members are not
asked; their changes stay in the proposal.

**Why:** Fabio, reviewing the branch: an owner who corrects a phone or address
while writing a proposal usually means it for the office, and going to the
settings afterwards is easy to forget. Asking keeps one-off changes (another
signatory for one client) out of the office's details.

## 2026-10-28 — A42, A24: "Nova proposta" button instead of a checkbox

**Was:** one optional checkbox in the creation form, "Começa como proposta"
(entry below, same day).

**Now:** a secondary "Nova proposta" button beside "Novo projeto" opens the same
form, titled "Nova proposta", and goes straight to the proposal generator after
creating. On phones the floating + opens a menu of the two.

**Why:** Fabio, reviewing it: a checkbox at the end of the form is easily missed,
and offices think of a new client's first step as a proposal. One form behind
both keeps a proposal a project in an early status, not a separate thing.

**Alternatives rejected:**
- *Two equal buttons.* Most creations are still projects; "Novo projeto" stays
  the main one.

## 2026-10-28 — A42 (new), A24: proposals, with a "Proposta" project status

**Was:** no proposals. A project was `active` from creation (A35), and its page
showed stages and files from the start. Creation asked for name, client, type,
stages and optional client emails (A24).

**Now:** staff generate a branded proposal PDF from the project page. Creation
gains one optional checkbox, "Começa como proposta", which starts the project in
a new `proposal` status: its client page shows only the proposal and the office's
contact details until staff mark it accepted. Proposal services and their texts
are separate from stages, saved as office presets. No emails, no online
acceptance.

**Alternatives rejected:**
- *Reuse the `draft` status.* A draft's client page is "not found", but the
  proposal is meant to be sent through the project page.
- *Every project starts as a proposal*, or *generating a proposal switches the
  status.* The first adds a click for offices that never send proposals; the
  second changes the client's page without staff expecting it.
- *Proposal items are the project's stages, with one description each.* The
  example proposals list services that are not stages (rendered images,
  lighting and plumbing as separate items), and their sales wording differs from
  a stage's description on the client page.
- *Show the planned stages beside the proposal.* They would be empty.
- *Email the client when a proposal is generated.* Offices may want to present
  it first.
- *Online acceptance.* The product is not a negotiation tool; the PDF keeps
  signature lines.

**Why:** Fabio, 28 Oct 2026, from two proposals of a friendly office: proposals
are written by hand today (with mistakes such as differing footers between
pages), and a project page with only a proposal should not look empty.

## 2026-10-28 — A40/A41: features per office; project members replace the typed "Responsável"

**Was:** every merged feature reached every office as soon as it was deployed;
there was no way to ship something to staging for a few offices only. A
project's responsible was a free-text detail, "Responsável" (A27), and the
painel's chips (PR #155) matched people by the words of that name.

**Now:** a feature can be switched on per office from the operator dashboard
(A40), off by default. The first is `project_members` (A41): staff tick the
office's people working on a project in the Projeto dialog; the chips and
"Meus projetos" go by account, and the client page shows their names as
"Responsável". Where it's on, the typed detail is no longer offered or shown;
offices without it keep the detail.

**Rejected:** a typed name alongside the members (outside architects, partner
offices): the filter would be loose again, and Fabio chose members only. One
responsible per project: offices work in teams. PostHog feature flags for A40:
an outside call on every request, and flags per person rather than per office.
A release branch or environment variable per feature: staging and main must not
wait for an undecided feature, and switching per office needs no deploy.

**Why:** Fabio, 28 Oct 2026: filtering by "Responsável" needs a way to assign
the office's members to a project, and he isn't sure it's wanted yet, so his
partners should try it on staging without it blocking other deployments.

---

## 2026-10-28 — A31/A34: renaming and hiding sections; dragging files to move them

**Was:** renaming or removing a section stayed in Drive (A31, 26 Oct). Dragging
a file onto another stage was "a later addition" (A34).

**Now:** "Renomear seção" and "Ocultar seção" on a section's "⋯". Hiding renames
its folder `_name`: the section and its files leave the page but stay in Drive,
and the confirmation says so. In edit mode a file card dragged onto a stage or
into a section moves there, as "Mover para…" does.

**Why:** Fabio, 28 Oct 2026. For a section that still holds files he chose
hiding over the alternatives:
- Moving its files up into the stage and trashing the folder fails for any file
  added through Drive, which `drive.file` can't move.
- Allowing removal only of empty sections means more clicks.
Hiding works for every section the app made and loses nothing.

---

## 2026-10-28 — A38 (proposed): a link to create an office, the base for signup

**Was:** only an operator creates an office and its address (the dashboard, or
`make tenant`); its owner then signs up through a one-time owner link (A36). An
open signup page was declined (A36, 25 Oct): "links we generate".

**Now (for review):** an operator can make a one-time link to create an office.
Its holder names the office and picks its `{address}.myunio.app` on Unio's
address; the office and address are created through the operator's lifecycle
login, the link is used up in the same transaction, and the browser goes on to
the new office's existing owner signup. Still no open signup: a link is needed,
and only an operator makes one.

**Why:** Fabio, 28 Oct 2026: "an office creation page that is only via
sharable link for now, but in the future we can use as basis for the actual
sign up page". It lets the person pick their own name and address (a trade-off
the owner-link flow recorded) without opening signup to anyone. The app's own
login gains no privilege: creation stays with the lifecycle login, and the new
table `office_signup_links` is granted to it alone (migration 0040).

**Not yet:** public signup without a link (needs rate limits, abuse checks and
perhaps payment, A38/section 22). On staging, offices it makes get an address
under `staging.myunio.app`, which isn't routed (staging serves one office).

---

## 2026-10-28 — A39: clients' and visitors' use of project pages, without cookies

**Was:** PostHog recorded staff only. Clients and suppliers stayed personless,
their browsers never loaded PostHog, and the privacy policy said visitors of
project pages are not tracked. The only visitor data was `file_transfer` bytes.

**Now:** the server also records what visitors do (unlocking a page, the
meeting's calendar file, share pages, email subscriptions, update emails sent
per office), each with an anonymous visitor id that changes every day and the
device kind. On project pages, visitors who
aren't signed-in staff get PostHog in cookieless mode: page views, where they
came from, clicks without their text, and a few named actions. Still no cookies,
no person profiles, no names or emails, no session recording. More staff
actions are sent (stages renamed, moved or removed, publishing, covers, office
settings, Drive connected, uploads with their size, the tour), and sign-ins say
how (password, Google, a link, joining). The browser sends no page title and
no project address (a project page is `/projeto` plus the project's id, Fabio's
choice: the address is made from the project's name) and keeps only `utm_` tags
from addresses. The privacy policy says what is measured on project pages and
shared files.

**Why:** Fabio (28 Oct 2026) wants to know whether offices use the features as
intended, what they use most, how clients use the project page, and what drives
costs (downloads, uploads, emails). Staff-only data answered none of the client
questions. Asked to choose, he took both the server-side anonymous events and
PostHog's cookieless mode in visitors' browsers now (rather than the browser
part later), and the daily visitor hash so distinct visitors can be counted.
Cookieless mode needs no consent banner: nothing is stored in the browser and
no one can be followed across days.

## 2026-10-26 — A31: sections in a stage, made from the page

**Was:** a stage's subfolders were shown as titled groups (one level), but only
folders made in Drive; creating folders belonged to an optional painel file
manager (A24, section 24), not built for the pilot.

**Now:** "Nova seção" in edit mode makes a subfolder of the stage's folder.
Staff upload into it from its own drop area and move files into it ("Mover
para…", within the same stage too). The page calls it a "seção", not a
folder. An empty section shows only to staff. Sections are named by their
name in requests, never by Drive id. Renaming and removing them stays in Drive.

**Why:** Fabio, 26 Oct 2026: the reading side already supported subfolders, and
offices group a stage's files (plans, renders) without leaving the site (A34).
The full painel file manager is still not needed for that.

---

## 2026-10-26 — A38/A39: on-demand file statistics and audited management

**Was:** a read-only dashboard, followed by lifecycle actions and PostHog links.

**Now:** extend the read-only view with project completeness and link status/usage;
load file sizes, types and quota only on request, without saved summaries. Use
PostHog for transfer trends. Lifecycle actions record a durable audit event;
audit browsing may follow later. Correct A38's stale read-login wording to match
section 21 and the earlier decision below (tenant-scoped app login for reads).

**Why:** Fabio wants to learn which measures are useful before adding reporting
tables. File statistics will not be needed on every visit. He approved the audit
events and implementation, with no actual share links or client content exposed.

---

## 2026-10-26 — A39 (new): product analytics with PostHog, server and browser

**Was:** no product analytics; the privacy policy listed Google Cloud and Resend
as the only providers.

**Now:** the backend sends staff actions and server errors to PostHog, tied to
the account's id, its role and its office, never the email or name. It runs only
where the token is set (production). The privacy policy names PostHog.

**Why:** Fabio wants to see how offices use the product. The PostHog wizard's
setup sent the staff member's email and name as person properties: Fabio chose
the id and role only (26 Oct 2026), which is enough to count and follow usage
without personal data at a US provider. He added the office as a group, so usage
can be seen per office. The wizard's Logs exporter (three packages for three log
lines, one per health check) was dropped: Cloud Logging and the email alerts
already cover it. It also failed every local run without a token, and read the
old app's `.env`, which would have sent tests' events to the real project; both
removed. The browser side (the wizard's too) read its key at build time; but
production deploys staging's image, so the key now comes from `/api/me` at run
time, to staff only. Its events that the server already sends (projects, stages,
share links) were dropped so nothing counts twice.

---

## 2026-10-26 — Section 5: Google sign-in's hand-off is Google's PKCE-bound code

**Was:** the shared return address completes login on the office through "a
short-lived, single-use handoff code" bound to the office and the browser, of
which only a hash is stored.

**Now:** the return is forwarded, unchanged, to the office's own address, and
Google's authorization code is that hand-off: Google makes it single use and
short lived, and it can only be redeemed with the PKCE verifier held in a
signed cookie for the office's address alone (with the flow's state and nonce),
so the same replay, wrong-office and wrong-browser refusals hold.

**Why:** the properties section 5 asks for come from the code's binding, not
from who mints it; minting a second code would add a table and a step for the
same guarantees. The Drive connection already forwards its return the same way.

---

## 2026-10-26 — A38: the dashboard reads with the app's own login, office by office

**Was:** (A38, earlier the same day) cross-office reads and the lifecycle
actions would both go through a separate database login.

**Now:** reads use the app's own login, scoped to each office in turn exactly as
a request is, so the isolation policy applies to every read and no login sees
every office at once. The separate login stays for the lifecycle actions
(creating, suspending, deleting offices), which need privileges the app lacks.

**Why:** found while building slice 1: with a handful of offices, a few queries
each is cheap, and it needed no new database login or privileges (so no schema
or infrastructure change for a read-only first slice). Codex's review of PR #138
pointed out the register still said otherwise.

---

## 2026-10-26 — A38 (new), section 21: an operator dashboard

**Was:** section 5 named a "Platform operator" with "operational tools with
audit", and section 21 said operators "can inspect redacted operational state",
but nothing was built: offices, owners and links were made with `make` commands
against the database, and debugging meant reading Cloud Logging by hand.

**Now:** a dashboard at `myunio.app/admin`: Google sign-in for allowlisted
operator emails, offices with counts and health, a support-ID lookup, creating
offices with their owner link, suspending, and deleting only a suspended office.
Audited; no client content; a separate database login for cross-office work.

**Why:** Fabio, 26 Oct 2026: to see who is on the platform, help clients with
issues and manage offices without terminal commands. Chosen over a password
account for operators (more to build and protect), over deleting in one step
(no way back), and over a separate service (more infrastructure for a small
team; the pages refuse every office's address instead).

---

## 2026-10-26 — A27: one survey stage, "Levantamento"

**Was:** 12 built-in stages, among them both "Levantamento" (site survey) and
"Levantamento e Diagnóstico" (Reforma's survey of the existing building).

**Now:** 11. "Levantamento" covers both; Reforma's usual stages list it with
Reforma's own description ("Análise das condições existentes, estrutura e
instalações."). Projects that had "Levantamento e Diagnóstico" show
"Levantamento" in its place (notes and folder kept); a project that had both
keeps the second as its own stage under the old title.

**Why:** Fabio, 26 Oct 2026: two stages named "Levantamento…" are redundant.

---

## 2026-10-25 — A36, section 5: a one-time owner signup link from a command

**Was:** creating an office's first owner required the operator to know the
person's name and email and run `make staff ROLE=owner`, which printed an invite
link to choose a password.

**Now:** `make owner-link TENANT=…` prints a one-time link, valid for 7 days by
default, without creating an account or requiring a name or email. Its recipient
chooses name, email and password, then confirms the email with the existing
6-digit code before using the owner account. The link is consumed atomically
with account creation. Only its hash is stored. The painel's shared link still
creates members only and neither lists nor revokes owner links.

**Why:** Fabio approved this smaller onboarding step and migration 0037 with the
`join_links` schema changes on 25 Oct 2026. It reuses the signup and confirmation
flow already built, while keeping office and address creation in operator
commands. A combined office-creation command and a guided setup checklist remain
future work.

---

## 2026-10-25 — A37, sections 7 and 15: "Baixar tudo", a password per link, staff copy any link

**Was:** a supplier downloaded files one at a time; a link had no password of
its own; only a hash of a link's token was stored, so only the device that made
a link could copy it again.

**Now:** "Baixar tudo" downloads every file of the link as one zip, a folder per
stage. The sender can protect a link with a password. The token is also kept
encrypted, so staff can copy any link from the project's list. A client still
sees and manages only the links made on their device (Fabio chose to keep it).

**Why:** Fabio asked for the zip and the password (25 Oct 2026), the slices left
for later. Keeping only a hash protected less than it seemed: a link opens only
files the client can already see, and staff need to resend links they didn't
make. Clients stay per device because anyone with the page's address counts as
the client, so letting every visitor see or manage every link would let anyone
with that address turn off the office's links to its suppliers.

---

## 2026-10-25 — A36, section 5: the shared link takes a password; a code confirms the email

**Was:** whoever opened the office's shared link gave a name and an email and was
emailed an invite link, on whose page they chose a password: two steps, and the
second only by email. One answer whatever the address, so the page never said
whether an account existed.

**Now:** one page asks for the name, the email and the password, and signs the
person in; the account does nothing else until a 6-digit code emailed to the
address is typed in (or the email's link pressed). "Reenviar código" and
"Corrigir e-mail" on that screen, and signing in again, cover an email that
doesn't arrive or a mistyped address. An address that already has an account is
refused with that reason.

**Why:** Fabio wanted the password on the sign-up page, without a separate step
reached only through the email, to get people onboarded. Considered and rejected:
confirming the email later as an onboarding step, with the account working
meanwhile (anyone with the shared link could use someone else's address until an
owner noticed); and a password on the first page with only a link to click (a
link opened on the phone lands outside the screen they signed up on, and whoever
receives an unrequested one could confirm an account set up in their name; the
code only works in the account's own session). The email still carries a link
too ("we can add code or link", Fabio): pressing it confirms the address but
signs nobody in, and the email tells anyone who didn't sign up to ignore it. The
remaining risk (someone presses an unrequested link) gives no more than the
shared link already does: a member's access, under another's address. Saying an address has an account tells only someone holding
the office's link, at its rate limit.

---

## 2026-10-25 — A37 (new), sections 7 and 15: sharing files by link

**Was:** an idea in future ideas (25 Oct 2026). Leaning: a link follows each
file's current version; staff see every link but don't control them; about 20
active links per project and about 20 full downloads per link per day.

**Now:** a link serves the exact versions it was made with (Fabio: "we should
serve the version that was sent"); the links list says when a file has a newer
version, and "Atualizar link" moves the link to it. Staff can turn any link off;
a client manages the links made on their device. One limit on downloads, 5 GB
per link per day, and none on the number of links per project (Fabio agreed);
new links are rate-limited per device.

**Why:** a supplier's quote should match the drawings they were sent, and the
office should know when a newer one exists rather than have the link change
under the supplier. Staff need a way to stop a link sent by mistake, since
clients have no account to do it from elsewhere. A link is a database row, so
counting them protects nothing; downloads cost transfer and can get the office's
Drive files throttled, so a single generous daily cap per link covers the real
risk, a leaked link.

---

## 2026-10-25 — A28, A32, section 10: reopening a stage emails the client

**Was:** only a stage completed (and the project completed) emailed the client;
reopening a stage emailed nobody and left the updates panel. The reopen
confirmation said nothing about email.

**Now:** reopening a stage is recorded (`stage_reopened`), emails the subscribed
clients ("A etapa 04 Anteprojeto foi reaberta.") and shows in the updates panel
as "Etapa reaberta" (Fabio, 25 Oct 2026). Its confirmation carries the same
"Clientes inscritos neste projeto serão notificados por e-mail." as completing's,
when someone is subscribed. An email names each stage whose state differs from
before the email's changes: completed then reopened (or reopened then completed
again) within the quiet period is still no news.

**Why:** a client who was told a stage was finished should hear that it is open
again; staff should know before confirming that the client will be told.

---

## 2026-10-25 — A25, section 12: versions from names, no document index

**Was:** versions needed a document index: `documents` and `document_revisions`
tables recording each logical document, its revisions (a sequence, an optional
label, the source, the published time) and a pointer to the current one, kept
up to date by the sync.

**Now:** versions are worked out from the file names each time a folder is
listed, which the page already does (A10): `Planta.pdf`, `Planta v2.pdf` and
`Planta v3.pdf` in one folder are one document, the highest version current,
with the same grouping rules as before (clear tokens only, within one folder,
clashes flagged). Nothing about files is stored, not even staff corrections
(join, split, choose current): a wrong grouping is fixed by renaming the file,
and the current version is always the highest. A version shows Drive's date
and no label (Fabio, 25 Oct 2026: "fine if we lose per-version
labels for now"). A file renamed out of its pattern, or moved to another
folder, leaves its group.

**Why:** came up while designing share links (future ideas): a link has to name
"this document, current version", and an index would have been a second copy of
what Drive's listing already says, with a sync to keep it right. Names give the
same answer for what offices do now, and a table of corrections wasn't worth
it either (Fabio): renaming the file fixes a wrong grouping. Given up: a label
per version, where each version came from, and choosing an older version as
current; an index can return if those are wanted.
A file with a new version shows "Atualizado" for 7 days from that version's
Drive date (Fabio: "only for a few days").

Also changed while building it (same day): section 12 said website uploads take
the next version number "under a lock". Uploads go from the browser straight to
Drive (A31), so a file only exists once its bytes arrive, and a lock while the
upload opens would not stop two uploads both becoming v3; holding the number
until then would mean storing a reservation, which this decision rules out. Now
the number is named when the upload opens, and two opened at the same moment
show as a clash for staff to rename, like any two files claiming one version.
Rare at a handful of offices, and nothing is lost.

And (Fabio, same day): only `v` numbers mark a version, "just use v1, v2, v3".
Section 12 also grouped the old app's `rev B` style (and the implementation
briefly `revisão 2`); a file named that way is now a document of its own,
renamed with `vN` if it should group. And a file shows its version from v2
("for v1 we can skip"): before, an unnumbered original displayed as v1; now v1
appears only in the file's list of versions.

---

## 2026-10-25 — Section 16: tours from the menus, no "?" buttons

**Was:** a "?" button started each area's tour: in the project page's staff bar
(the setup tour) and the painel's top bar (the painel tour). The account menus
and the phone's drawer gained the same item on 22 Oct 2026, so each tour had two
ways in.

**Now:** only the menus ("Ver o tour da página", "Ver o tour do painel"). An
archived project's menu doesn't offer its tour, as its staff bar didn't.

**Why:** Fabio, 25 Oct 2026: the "?" duplicated the menu item and took room in
bars that are tight on phones. The setup tour still starts by itself on a staff
member's first project page, so nobody depends on finding it.

---

## 2026-10-23 — Section 10, A28, A32: stages complete independently

**Was:** a project had one current stage. Staff moved it on with "Marcar etapa
como concluída" (the next stage became the one in progress) and back with
"Reabrir etapa"; the last stage's button completed the project, and "Reabrir
projeto" reopened it. The page showed the stages as a timeline with the current
one highlighted, the painel cards "Etapa atual" and its name, and emails said
"O projeto avançou para a etapa …".

**Now:** stages are independent and can be completed in any order (Fabio,
23 Oct 2026). Every stage has its own "Marcar como concluída", or "Reabrir
etapa" once completed, each after a confirmation. The page lists the stages as a
checklist under a thin bar of how many are completed and opens the first stage
still open; the painel cards say "X de Y etapas concluídas" with the same bar.
Emails and the updates panel name each stage completed (and still completed).
The project is completed by staff, not by its last stage (Fabio, 23 Oct 2026:
"just so we're sure before sending any emails or displaying as complete"):
completing the last open stage asks "Concluir o projeto?", and "Concluir
projeto" stays available while every stage is completed. Reopening a stage of a
completed project, or adding one, makes it active again.
`projects.current_position` stays in the database, unused, until the change is
confirmed; old `stage_advanced` events are kept but no longer shown or emailed.
For one release the previous `POST …/progress` route and the `current_position`
and `current_stage_title` fields keep working (computed from the completions),
for a tab still running the previous build during a deploy (A30).

**Why:** offices don't always work through stages in order (Fabio); one current
stage couldn't show two in progress, or a later one finished first.

---

## 2026-10-23 — A27, section 10: project page follow-ups

**Was:** a meeting had both a place and a video link field; "Adicionar etapa"
offered a list and, separately, a field for the office's own stage; only a
stage's number or head opened it; the painel's logo wasn't a link; the built-in
details had no total area.

**Now:** the meeting is "Presencial" or "On-line", and only that one's field
shows and is saved; "Adicionar etapa" is one list ending in "Etapa
personalizada…", which asks for the name; a closed stage opens on a click
anywhere on it (a shade darker under the mouse), an open one closes from its
head; the office's mark leads back to the projects from every painel screen
(ui/OfficeBrand, shared with the project pages); "Área total" is a built-in
detail (migration 0031, data only), listed after "Área construída".

**Why:** Fabio's review of the redesign (23 Oct 2026).

---

## 2026-10-23 — A24, A27, section 10: the project page on the painel's patterns

**Was:** the project page kept the prototype's look: a light grey page, the name
as "/casa **jardim**", a dark band across the current stage, a vertical
timeline of numbered circles, a ☀/☾ button, the details as a plain list with
"Cliente" one of the details staff could add, and a separate progress rail
("Etapa atual", "Reordenar etapas", "Voltar etapa", "Avançar para…"). The file
tools had their own search, a type and an order dropdown without direction.

**Now:** the painel's patterns (Fabio's 004.pdf): white page, the name in
capitals, grey rounded panels for each stage (the current one edged in the warm
colour, none of them a dark band), the stages as a numbered list that opens each
one, one rounded row per detail with the client's name from creation first
("Cliente" is no longer a detail to add, nor shown if saved before), the next
meeting in a grey panel with "Agendar reunião" in edit mode. The header has the
updates bell and the same menu as the painel (ui/HeaderMenu): "Modo escuro", and
for staff their initial, the tour and Sair. No progress rail: the current stage
has "Marcar etapa como concluída", which asks first and says the next stage
starts (the last one's completes the project); the stage finished last has
"Reabrir etapa"; a finished project's last stage has "Reabrir projeto";
"Reordenar etapas" sits beside "Adicionar etapa". The files' search and order
are the painel's (ui/SearchBox, ui/SelectField, ui/sort): one dropdown of order
and direction. The floating staff bar stays, its chosen side in the sketch's
lime. The design values (colours, corners, text sizes) are one file,
styles/tokens.css, loaded by the painel and the project page alike.

**Why:** Fabio's answers on the sketch (22–23 Oct 2026): the same patterns for
clients ("of course they shouldn't see photo inputs"); "remove client as an
option since that's populated from creation"; the theme switch "goes into the
menu same as the menu from painel. This should be a standard component"; remove
the section that advances a stage in favour of "mark step as complete" in the
current stage, with a dialog; search and sort "the same pattern as the painel
(one sort dropdown)", shared. **Set aside:** the sketch's full-width lime bar
(Fabio: keep the floating one, with some of the colour). **Kept for later:**
storing short type names per type waits for office-defined types (A27).

---

## 2026-10-22 — A24, A32, section 10: the painel redesign

**Was:** the card's pencil opened its menu; "Sem e-mail do cliente → Adicionar"
opened the whole "Projeto" dialog; the top bar showed "Conectado como …", a
☀/☾ theme button and "Sair"; completed projects were folded under a
"Concluídos" toggle; the list had no type filter; an office with no projects
saw "Novo projeto" in a toolbar and a dashed box.

**Now:** the card's menu opens from a "⋯" on the photo (same items). "Adicionar"
opens a small dialog with only the client's addresses (the "Projeto" dialog
still edits them too). The top bar has the sections in small capitals, "?" and
a round initial that opens an account menu: who is signed in, "Modo escuro" and
"Sair" (phones keep the ☰ drawer). "Em andamento" and "Concluídos" are both
open card grids under grey bars. Chips filter by project type, one per type in
use, shown only with two or more types. With no projects yet, the toolbar and
chips are hidden and an empty state with faded cards offers "Novo projeto".
Each first step's explanation sits behind an ⓘ instead of under its title.
After review the same day: a card lifts under the pointer (darker edge, soft
shadow) instead of turning charcoal; the sort is one dropdown of order and
direction together ("Nome: A–Z"), without the separate "Recentes ↓" button;
"Concluídos" shows its first 8 with "Ver todos (n)" (all of them while
searching); a search with no results offers "Limpar busca"; the painel tour is
also in the account menu and the phone's drawer; type chips wrap on phones
instead of scrolling sideways; no text below 11px (10px on phones), from one
set of text sizes in `global.css`. Then: each screen names itself in the browser tab
("Equipe · Configurações · Alinea"); a "Pular para o conteúdo" link for keyboard
users; screen readers hear how many projects a search or a chip leaves; the
search and the chosen type are kept in the address (`?q=…&type=…`); faded cards
while the list loads; the last update as "há 3 dias" (the date past a month,
the exact moment on hover), on one line so cards still line up; on phones,
something focused scrolls clear of the floating search. Also the project page's staff
bar (Painel, Ver como cliente / Editar, link, "?") is solid and inverted
instead of translucent, with a ring in the page's colour, because it blended
into the page (Fabio). Then Configurações, on Fabio's mockup: a
plain title, small-capitals tabs, each tab's content in a grey rounded panel
(the same one as Primeiros passos), rounded fields, pill buttons across the
staff app, and notices of things to do with an edge in the warm colour.

**Why:** Fabio's redesign of the painel (003.pdf, 22 Oct 2026), with his
answers: "⋯" rather than the design's "+" for the menu; the ⓘ instead of a "+"
for the step explanations ("+" reads as "add"); a dedicated dialog for client
emails "for ease"; the empty state because "we don't need the search bar on
top" before there are projects. The review changes are his answers to
suggestions (the charcoal hover is a lot across a grid; the direction button
was easy to misread; "I hate horizontal scroll on phones"). **Kept:** "?" for the painel tour (section 16),
although the design leaves it out. **Short names:** the chips show the
design's short names ("Interiores"), from the text catalogs for the four
built-in types (Fabio: "fine for now"); any other type shows its full name.
Storing a short name per type in the database waits for office-defined types
(A27).

## 2026-10-20 — A36 (new), section 5: owners invite staff from the painel

**Was:** section 5 deferred invitation screens as an add-on for larger offices;
staff accounts were made with the `staff` command, which prints a one-time link
to pass on.

**Now:** Configurações → Equipe. An owner invites a person (name, email, role),
and the app emails the one-time link, with "Copiar link" too. An owner can also
turn on a shared office link, for 24 hours: joiners give a name and an email and
get the same emailed link, so they always prove the email is theirs, and they join
as members.

**Why:** Fabio (20 Oct 2026): offices should add their own people rather than us
doing it for them, and asked for both a personal invite and a shared link.
**Considered and set aside:** a shared link that creates the account on the spot
with a password typed there. Section 5 requires invitations to bind a verified
email, and a link passed around a group would let anyone claim any address.
**Kept for later:** removing active staff and changing roles.

---

## 2026-10-20 — A32: clients add themselves to a project's emails

**Was:** only staff listed the client's addresses (the Projeto dialog, and since
earlier today creation and edit mode).

**Now:** the project page offers "Novidades por e-mail". The address is listed at
once and gets a welcome email saying so, with a small "Não foi você?" link to stop
them. A client who had unsubscribed can sign up again this way; staff still can't.

**Why:** Fabio (20 Oct 2026) asked for clients to sign up themselves, and then for
no confirmation step: simpler for clients. **Considered and set aside:** a link to
confirm before listing (double opt-in). It stops anyone signing up a stranger, but
the welcome email lets that person leave with one click, and the device limit
caps how often it can happen; for a handful of offices that's proportionate.

---

## 2026-10-20 — A24, A32: the client's emails asked at creation, and missing ones flagged

**Was:** creation asked for the name, the client, the type and the stages; the
client's email addresses were added afterwards in the Projeto dialog, opened from
the card's menu. Nothing showed that a project had none.

**Now:** "Novo projeto" asks for them too, optionally. A project nobody receives
updates for (no address, or only unsubscribed ones) shows "Sem e-mail do
cliente" on its painel card, and a notice in the project page's edit mode; both
lead to adding them.

**Why:** Fabio (20 Oct 2026): the emails are an important part of the process,
and tucked in the settings they felt like an afterthought. Clients signing up
for the emails themselves is a separate change.

---

## 2026-10-19 — Plan section 16: the example project at the top of Primeiros passos; a painel tour

**Was:** the example project's entry was an optional line at the bottom of
Primeiros passos ("Ver um projeto de exemplo"), and "the painel explains
itself": no tour in the painel.

**Now:** an invitation at the top of Primeiros passos, with the example's cover,
leads to the example before the first steps. "?" in the painel's top bar starts
a short painel tour on demand whose last step opens the example. A "?" button is
how any area offers its tour.

**Why:** Fabio, 19 Oct 2026: a new office's first project page looks empty, so
"we'd like them to look at the example project first". On a phone the steps
fill the first screen, so a line below them (or an empty projects list) isn't
seen. He liked the tour "as a button somewhere", reusable, rather than a tour
that starts by itself; an empty projects list was dropped because the steps are
on screen whenever it is.

## 2026-10-19 — A24: the card's pencil opens a menu; A35: nothing about publishing in the staff bar

**Was:** in the painel, a card's pencil opened the "Projeto" dialog straight away,
holding the name, client, cover, client link, access, client emails and
"Arquivar" (which archived at once, with "Desfazer"). On the project page, the
staff bar said "Publicado" under the name, and offered "Publicar" on a draft
left over from before A35.

**Now:** the pencil opens a short menu: "Trocar foto" (the photo picker and
cropper, saved on its own), "Remover foto" when there is one, "Configurações do
projeto" (the dialog, now without the cover or archiving) and "Arquivar projeto",
which asks for confirmation first ("Desfazer" stays). The staff bar has no
"Publicado" and no "Publicar"; the publish endpoint stays, unused, for when
drafts return.

**Why:** Fabio, 19 Oct 2026, reviewing the painel: the dialog was "getting too
big", so the edit button should show "a little pop up menu with a few options:
change photo, project settings, archive project for now", with archiving
confirmed. And since there are no drafts for now, "there shouldn't be anything
about publicar anywhere".

## 2026-10-18 — Plan section 9: another Google account may replace the office's folder

**Was:** reconnecting never replaced the office's folder. A grant from another
Google account was refused ("Esta conta Google não acessa a pasta do
escritório"), so an office could not move to another account at all.

**Now:** after a clear warning that the projects' files stay in the old account,
the owner may connect another account: the office starts afresh there (new root
and empty project and stage folders; covers and logo dropped; no emails for
files re-uploaded). The same account still keeps its folder.

**Why:** offices do change accounts (a personal Gmail to Workspace, a partner
leaving), and being stuck is worse than starting the files afresh. The app's
Drive grant (drive.file) cannot reach the old account's files, so nothing can
move across automatically; a migration tool is a future idea. Fabio, 18 Oct
2026: "just warning that they'll lose everything, very clear and bold warning,
is fine".

## 2026-10-18 — A24: the project's name also editable from its title; shorter client names

**Was:** A24 had the painel's "Projeto" dialog alone edit the project's name; the
client name took up to 48 characters, the office's name up to 80.

**Now:** in the project page's edit mode the title has its own edit button (the
same change as the dialog's; the page's address stays). Client names take up to
30 characters and office names up to 28, checked only when a name changes, so
names saved before stay; the database keeps 48 and 80.

**Why:** Fabio, 18 Oct 2026, reviewing the client page: "Let's make the title
editable in the project page", and "We can make it 30 chars for clients, and if
there's a problem we will expand" (and 28 for the office's name), so names fit
the page on a phone without being cut off.

## 2026-10-17 — A35: no drafts for now; a new project is published at once

**Was:** a new project started as a draft ("Rascunho", 15 Oct): staff saw it,
its client page answered "not found" until staff pressed "Publicar".

**Now:** creation makes it `active`; no publish step or drafts group. The
`draft` status stays allowed in the database, unused, and existing drafts were
published. "Publicar" stays on a draft's staff bar, for one left over by the
previous release during a deploy (A30).

**Why:** Fabio, 17 Oct 2026: "Another thing I think we wanna drop for now is the
Draft projects. We wanna publish them straightway". Kept in the schema because
"for now" leaves room to bring drafts back.

## 2026-10-17 — A21 decided: office subdomains behind a load balancer

**Was:** open between A, `{office}.{product-domain}` behind a global load
balancer (~$18.25/month fixed), and B, one domain with office paths, with A
recommended for anything clients see.

**Now:** A, on `{office}.myunio.app` (A33). The balancer is built before the
second office's first client link, and `alineaarquitetos.com` and `myunio.app`
move behind it then. Staging stays on a free Cloud Run domain mapping.

**Why:** Fabio, 17 Oct 2026: "let's do the load balancer, I have some credits for
the first 3 months anyway". The cost that reopened the question is covered for
now, and every B front door had a production caveat (Preview, or a 60-second cut
on file streams).

## 2026-10-17 — A34 added: staff change files on the website, not in Drive

**Was:** sections 9 and 11 had the site offer an obvious "Open in Google Drive"
link, and "Open in Drive" for files the office's grant cannot change; the
prototype's file menu had "Abrir no Google Drive".

**Now:** no link to Drive from the project page (the Drive settings page keeps
its link to the connected folder, which is about the connection). The file menu offers "Definir como capa", "Mover para
outra etapa" (a list of stages) and "Ocultar do cliente"; dragging onto a stage
comes later as another way to move. For a file put straight into Drive, the site
says where to make the change.

**Why:** Fabio, 17 Oct 2026: "We don't wanna forbid them from using google drive
but as much as possible we should allow changes in the website really". Dragging
is the nicest way to move, he added, but can follow later.

## 2026-10-17 — A33 added: the product is Unio, on myunio.app

**Was:** the product name and domain were open (section 24); the plan wrote
`{product-domain}` throughout, and A23 kept the first office on
`alineaarquitetos.com` partly because there was no product domain yet.

**Now:** the product is Unio and its domain is `myunio.app`, registered at
GoDaddy. Alinea stays on `alineaarquitetos.com`; later offices go on
`myunio.app`. Whether they get subdomains or paths there (A21) is still open, as
is the hosting region.

**Why:** Fabio, 17 Oct 2026: "Unio and myunio.app".

## 2026-10-16 — A10: new files found by a scan for the pilot, not the changes feed

**Was:** section 13 had the sync job read the reader identity's Drive changes
feed from a stored cursor, with a daily reconciliation scan as repair.

**Now:** each maintenance pass lists every published project's stage folders,
as the client page does, and records a file it shows for the first time as "file
published". A project's first scan records what is there without emailing. The
changes feed comes later, when versions need it or scanning gets costly.

**Why:** with a handful of offices the scan costs a couple of hundred Drive calls
a pass, reuses the page's tested listing (hidden names, folders that left their
project), works the same on local folders, and cannot miss a change, so it needs
no cursor or repair pass. The feed needs all of that plus a scan as repair
anyway. Fabio, 16 Oct 2026: "we can start with the scan for now".

## 2026-10-16 — A32 added: client email updates

**Was:** section 14 described batching and privacy for email, and A12 set the
45-minute quiet period with a 2-hour hold "to confirm with a pilot office"; the
recipients, what triggers an email, and the sender were open.

**Now:** staff list several client addresses per project in the Projeto dialog.
Emails go out for new files, a stage advanced or the project completed, and a
meeting scheduled, changed or removed, not for a stage's note. 45 minutes and 2
hours stay for the pilot. Each office sends from its own domain once verified
(Alinea: `alineaarquitetos.com`), otherwise from the product's general domain
under its name; replies go to the office's contact email. One Cloud Scheduler job
runs the maintenance pass every 10 minutes, on staging first.

**Why:** Fabio, 16 Oct 2026: recipients in the Projeto dialog, "yes"; triggers,
"not for notes, but meetings yes and files/stages"; timing, "yes"; the scheduler,
"sure". On the sender, a general domain is being set up for the product: Alinea
keeps its own, other offices use the general one.

## 2026-10-16 — A31 added: uploads go from the browser straight to Drive

**Was:** slice 3b listed "resumable upload into a stage" and "Ocultar do
cliente" with no decisions on who, how large, or how.

**Now:** any staff member uploads from the project page's edit mode; at most
100 MB a file; the browser sends the file to a Google resumable upload the app
opens in the stage's folder, so Cloud Run (32 MB a request) never carries it.
Hiding renames the file with a leading `_`. A same-name file is kept beside the
other for now.

**Why:** Fabio, 16 Oct 2026: "for now, any staff members"; files straight to
Drive "even better"; 2 GB is large, "let's say like 100MB for now"; `_` is fine;
same names don't matter for the short time before versions. The `drive.file`
limit on hiding is Google's: the office's grant sees only what the app created.

## 2026-10-16 — A10: pages read Drive live; the sync job only notices changes

**Was:** a polled sync (about every 10 minutes in the POC) indexed Drive into the
database, and the client page showed that index, so a new file appeared only
after the next pass. The plan asked to show that delay rather than promise
"instant".

**Now:** the project page lists each stage folder from Drive on every visit
(built in step 2.5), and a file opens only while Drive still lists it there. A
public page's browser keeps the list for at most two minutes; staff and
password-protected pages are never cached. The sync job remains, but only to
notice changes: emails (A12), "Atualizado" and the updates feed (A28), and the
document index once versions (A25) arrive.

**Why:** live reads were already needed so a removed or moved file stops
opening at once (A05). With them, a stored copy for display adds a delay and a
second source of truth for nothing. At a handful of offices the extra Drive
calls per visit are cheap. Fabio agreed, 16 Oct 2026, and chose a short browser
cache of two to three minutes over none.

## 2026-10-16 — A28 (interim): what moves "Atualizado" until the updates feed exists

**Was:** A28's feed of client-visible events (`project_events`) decides the
project's "last updated"; that feed isn't built yet.

**Now:** until it is, edit mode moves `last_activity_at` for the changes a
client notices: a stage's note, the meeting (set, changed or removed) and stage
progress. Fixing the description or details doesn't. In edit mode's part 2,
stage folders follow the stages in Drive: renaming or reordering renames the
"NN - title" folders, adding creates one, removing keeps the folder and its
files (the confirmation says so), and a Drive failure saves nothing.

**Why:** Fabio's choices before the overnight run (16 Oct 2026).

## 2026-10-16 — A06 detailed: how the client password works

**Was:** public or password-protected access, details open.

**Now:** staff set the password in the "Projeto" dialog (at least 6
characters, no generator). The client types it once per device, which stays
unlocked for 90 days. After five wrong tries a device waits 15 minutes; the
office gets no email. A new password, or a change of access mode, ends every
earlier unlock. Changing the page's address there keeps the old link working
(A29).

**Why:** Fabio's choices before the overnight run (16 Oct 2026): fewer retypes
for clients, a simple form for staff, and a limit proportional to a shared
link's password.

## 2026-10-16 — A20: the client page is React too

**Was:** client project pages server-rendered with Jinja (fast, simple, good link
previews); only the staff administration in React.

**Now:** the client page is a React app as well: a separate, small bundle served
by the same service. The server still renders what must not wait for scripts: the
preview tags (title, description, cover) that WhatsApp and other apps read, "not
found" for drafts and unknown addresses, redirects from old addresses, and the
password check. Staff editing code loads only when staff press "Editar".

**Why:** A24 (narrowed 16 Oct 2026) made the project page the main place staff
edit content, in an edit mode that shows the page as the client sees it with
controls in place. With Jinja, every section would exist twice (template for
viewing, component for editing) and drift; one React page avoids that and reuses
the painel's pieces. Cost accepted by Fabio: the page needs JavaScript and a first
visit loads slightly slower.

Also recorded the same day: Alinea has no real projects yet, so importing the
current site's projects (step 2.7) is dropped.

## 2026-10-16 — A27: the project type is chosen at creation and ticks its usual stages

**Was:** creation offered three stage templates (Padrão, 7 stages; Interiores, 6;
Sem etapas), and the template set the project type. Built-in stages had two
texts: what happens and what the client receives.

**Now:** creation asks for the project type (Projeto Arquitetônico, de
Interiores, de Reforma, de Paisagismo). All 12 built-in stages are listed in one
order; the type's usual ones come ticked, and staff tick or untick any. Each type
describes its stages in its own words; a stage outside its type's list uses a
general description. One description per stage, no deliverables text. The old
stages (Proposta, Projeto 3D, Layout, Entrega Final, Serviços extras…) and the
templates are removed, and so are the projects made with them. The general
descriptions were drafted from the partners' per-type texts, for them to confirm.

Migration 0013 deletes data and removes columns, tables and an API route in one
release: a deliberate pre-pilot exception to plan section 19 (expand, migrate,
contract) and A30 (compatible API changes). Nothing needs recovering: production
has no projects, and staging's were tests.

**Why:** Alinea's partners wrote the stages each type of project goes through
(Fabio, 16 Oct 2026). The lists overlap heavily and share one order, so a single
list with defaults per type is simpler than templates and lets staff fit each
project. The old stages belonged to the current site's way of working; the
projects using them were tests, so removing them keeps the data clean.

## 2026-10-16 — A24 narrowed: the painel edits settings only

**Was:** details, stages, progress, meeting and the other project content could
be edited in two places: a painel form and the project page's staff edit mode.

**Now:** content is edited only on the project page (edit mode). The painel
edits the project's settings, following the prototype's "Projeto" dialog: name,
client, cover (also from the card's photo button), client link and access (once
the client page exists, slice 2), and archiving. Project type is one of the
details, so it moves to the page. No delete for now; the prototype has none.

**Why:** Fabio, reviewing the P3 proposal: editing belongs where the client sees
the result; two editors for the same content means twice the work and two
places to keep consistent. The cover stays in the painel too, as in the
prototype's cards.

## 2026-10-15 — A07: project creation within the request for the pilot

**Was:** creation as a durable provisioning operation: the project saved as
`provisioning`, a worker creating the Drive folders with checkpoints and leases,
`202` plus an operation URL the painel polls.

**Now:** for the pilot, creation runs within the request: folders first, then
every row in one transaction; any failure saves nothing and trashes the new project folder (best effort). A one-time creation key makes a retried or double-sent request
return the project already created. The durable operation stays the eventual
design (plan section 10).

**Why:** there is no worker yet (A09's maintenance endpoint is not built), a
creation is about eight Drive calls that finish in seconds, and a handful of
offices create a few projects a month. The remaining gap, a crash between the
folders and the save, leaves only an empty folder in the office's Drive, which
nobody sees as a project. Agreed with Fabio for step P2.

## 2026-10-15 — A26 refined: built-in content moves from code enums to reference tables

**Was:** project types, detail types, built-in stages (with their explanations)
and stage templates were enums in code; columns stored their keys with a CHECK,
and their texts lived in the translation files.

**Now:** the code keeps enums only for values it **acts on** (status, access
mode, roles, a detail's value type…). Content the app **only displays** is rows
in reference tables (`project_types`, `detail_types`, `stage_definitions`,
`stage_templates` + `stage_template_stages`), each with its texts per language,
referenced by foreign keys; a detail row also carries its value type so the
database alone guarantees an area is a number. The code keeps enums naming the
built-in rows (Fabio likes them), kept in step with the rows by a test.

**Why:** Fabio questioned the database storing references whose meaning lives
only in code. CHECKs kept data and code from drifting, but content belongs with
the data: the database describes itself, foreign keys give real integrity, and
offices' own details, stages and templates (slice 3 and later) must be rows
anyway. Cost: translations live in two places (interface text in files, content
in the database), with tests covering both.

## 2026-10-15 — project status gains "draft"; meetings become a list; one slug table

**Was:** project `status` unspecified beyond a field; one current meeting per
project ("supports current single meeting first"); old slugs in a separate
`project_slug_aliases` table next to `projects.slug`.

**Now:** status `draft` (unpublished; the client page is not found until staff
publish), `active`, `completed`, `archived`. Meetings are a list per project and
the client page shows the next by date. Every slug a project has had is a row in
`project_slugs`, exactly one current, one namespace per office (A29).

**Why:** the prototype has a "Rascunhos" group for unpublished projects (Fabio
confirmed). A list of meetings costs nothing extra and removes stale past
meetings from client pages by design. One slug table enforces A29 with a single
unique constraint instead of keeping two places in step.

## 2026-10-15 — prototype review and Codex review of the plan: A12, A23, A24, A25 refined; A26–A30 added

Two inputs: the staff/client prototype as iterated in
[`arqprojprototypes`](https://github.com/fabiogelbcke/arqprojprototypes) (its
functionality, not its layout, which is still in flux), and a Codex review of the
plan that Fabio relayed.

- **A12 (email batching).** *Was:* the quiet period described as an "undo window"
  in which a mistaken upload "never reaches the client", with an example sending
  at 11:35. *Now:* it prevents an email about withdrawn files, not exposure,
  since files publish as soon as they are found; a batch becomes due by the
  rules and is sent by the next maintenance run, now every 10 minutes instead of
  hourly (A09 updated to match); the 2-hour hold counts from the first
  publication. *Why:* the old wording promised something the
  design does not do, and the timing ignored when maintenance actually runs.
- **A23 (first office's domain).** *Was:* hosting of the custom domain left
  implicit. *Now:* it stays on the existing free Cloud Run domain mappings of the
  `portal` service; the rewrite deploys as a new revision of that service.
  *Why:* checked how the domain is served today; this costs nothing extra.
- **A24 (editing).** *Was:* cover changed on the project page or in project
  settings; painel fallback cover showed the client's name over a blurred photo.
  *Now:* also changeable from the painel card; the fallback is a plain
  placeholder photo. *Why:* prototype review.
- **A25 (versions).** *Was:* new files named `Planta v3.pdf` everywhere; grouping
  by "clear version token" without collision rules. *Now:* clean name plus a
  version badge on the client page, versioned name only for the Drive copy;
  exact same-name uploads also group; grouping within one folder only; clashes
  flagged, never merged; current = highest version; staff corrections persist.
  *Why:* Codex found the grouping rules underspecified; Fabio preferred showing
  the version separately.
- **A26 (new): built-in options in code, translated; office text as typed.**
  *Was:* "preserve English capability" with no rule for what is translated, and
  detail presets seeded as Portuguese text. *Why:* stored Portuguese labels
  cannot be translated; Fabio scoped translation to the product's text and its
  standard options.
- **A27 (new): typed details and a project type field, built-ins only for the
  pilot.** *Was:* project type and details were free label/value pairs, with
  office-defined presets. *Why:* the prototype sorts and labels projects by type,
  and formats areas and dates. Office-defined details and types were deferred
  (Fabio): they add a definitions table, a "built-in or custom" rule and an
  options editor, and can be added later without converting existing rows.
- **A28 (new): one feed of client-visible events.** *Was:* `publication_events`
  for email only. *Why:* the prototype's "latest updates" panel and "last
  updated" date need the same events, including notes and meeting changes.
- **A29 (new): used slugs stay reserved.** *Was:* old slugs redirect, but nothing
  stopped another project taking one. *Why:* an old client link could land on
  the wrong project (Codex). Deleted projects are soft-deleted and keep their
  slugs too.
- **A30 (new): staff app/API compatibility across deploys.** *Was:* "one revision,
  so the staff app can never run against another API version". *Why:* false for
  tabs already open during a deploy (Codex).
- **Section 9, unshared folder recovery.** *Was:* always create a new folder and
  rebind. *Now:* ask the owner to share the existing folder first; new folder only
  as fallback; to be verified live. *Why:* our writer's limits do not bind the
  owner, and the original folder may hold client files (Codex).

## 2026-10-15 — staff accounts: users + memberships → one account per office

**Was:** people (`users`) separate from offices, linked by `memberships` carrying
the role (plan sections 5 and 7), so one account could work in several offices.

**Now:** each staff account belongs to one office (`users.tenant_id`, with the
role on the user); an email is unique within an office. Someone working for two
offices has two accounts.

**What changed the answer:** for the pilot nobody belongs to two offices, and the
cases that might (freelance consultants, our own support access) are better served
by project collaboration and a separate admin mechanism. Without memberships,
`users` is an ordinary office table under the same isolation rule as every other,
instead of needing its own "visible through a membership" policy, and managing an
office's staff is one list in one table.

**What it costs:** a person in two offices has two logins. Moving to users +
memberships later is a routine migration; merging duplicate accounts of the same
person is the only awkward part.

---

## 2026-10-14 — A16: Neon (candidate) → Cloud SQL for PostgreSQL

**Was:** managed PostgreSQL with Neon as the initial candidate, mainly for its
free tier and scale-to-zero; the cost comparison budgeted the POC on Neon Free.

**Now:** Cloud SQL for PostgreSQL, one smallest shared-core instance in us-east1,
with separate databases and users for staging and production.

**What changed the answer:** the money involved is small (about $9–10/month)
next to what it buys for an app holding a paying office's data. Neon runs on
AWS or Azure, so from Cloud Run in us-east1 every query would cross clouds,
adding roughly 10–15 ms each; a page with ten sequential queries loads
noticeably slower. Cloud SQL sits in the same region, connects through Cloud
Run's built-in connector with IAM login (no stored password), keeps 7 days of
daily backups, never sleeps, and keeps hosting on one bill and one permission
system.

**What it costs:** the monthly fee instead of free; the smallest machines have
no uptime SLA and few connections. **Lost:** Neon's instant database branching,
convenient for testing but not required.

---

## 2026-10-14 — A25 (revises A08): explicit revisions only → `vN` naming, automatic grouping kept

**Was:** A08 and section 12 replaced filename-based versioning with explicit
document/revision records. Files added through Drive would only be *suggested*
as versions of each other; staff confirm, otherwise each file is its own document.

**Now:** the office convention is `v1, v2, v3`. Each file has "Enviar nova
versão", and uploading a file whose name already exists in the stage asks whether
it is a new version; if so it is stored as the next `vN`. Clear version tokens in
names added through Drive still group automatically, as the current site does.
The database records of A08 remain the underlying model.

**What changed the answer:** the office asked for it. Architects should not type
version numbers, and automatic grouping is how the current site already behaves,
so taking it away would be a regression they notice. Explicit records still
matter for ambiguous names, which stay separate unless staff group them.

**Rejected:** renaming the existing file to `v1` when a second version arrives.
The `drive.file` grant cannot rename files the office added through Drive, so it
would only work sometimes. The unnumbered original is *shown* as v1 instead.

---

## 2026-10-14 — A23: custom domains deferred → first office keeps alineaarquitetos.com

**Was:** custom customer domains explicitly deferred; every office on the product
domain (`{office}.{product-domain}`, A21).

**Now:** the first office is served at `alineaarquitetos.com` by the shared
deployment, through a `tenant_domains` row. Other offices still wait for the
product domain, and A21 can be decided then.

**What changed the answer:** there is no product domain yet, the first office's
clients already use links on that domain, and for the next weeks it is the only
office. The tenant-by-hostname design already supports it, so it costs no
separate deployment.

---

## 2026-10-14 — A22: `/p/{random token}/{slug}` → `/{slug}`

**Was:** section 6 recommended `https://office.product/p/{public_token}/{optional-slug}`:
a stable random token so URLs are harder to guess, with old URLs aliased.

**Now:** `/{project-slug}` on the office's address, exactly like the current site.
Slugs are unique per office and stable once shared; a deliberate slug change
keeps the old one redirecting. Privacy for a project comes from the optional
password (A06), not from an unguessable link. Also dropped from the current
site: the painel warning that a link taken from the folder name is easy to guess.

**What changed the answer:** readable links are part of the product the office
shares with clients, and the existing links must keep working. The token never
made a public page secret anyway; the plan already said public mode "does not
turn into a secrecy promise". Offices that need privacy have passwords.

---

## 2026-10-14 — A21: office subdomains (agreed) → reopened as an explicit choice

**Was:** office URLs use `{office-slug}.{product-domain}`, listed as a confirmed
choice in section 1. The cost comparison already noted that this needs a load
balancer and that a cheaper POC route "needs agreement", but no decision existed.

**Now:** open, with two options recorded in section 4: A, office subdomains behind
a global load balancer; B, one domain with the office in the path. The plan
recommends A for anything clients see and the `run.app` URL with paths for
internal testing, pending Fabio's decision. Section 1, register row A21, section 5
(which assumes A) and section 24 updated.

**What changed the answer:** cost visibility, and a correction. The load balancer
is a fixed ~$18.25/month before traffic, which is most of the pilot's hosting
bill. B looked free because Cloud Run has its own domain mapping, but Google marks
that feature Preview and "not recommended for production services". The other
cheap front door, Firebase Hosting, cuts every request at 60 seconds, which
breaks streaming large files to clients (A11), and forwards only one cookie named
`__session`. So B's saving comes with a production caveat whichever way it is
done, and that tradeoff deserves an explicit choice rather than a silent default.

**What it costs to defer:** nothing until a client link is shared. After that,
changing scheme means redirecting every shared link permanently.

---

## 2026-10-14 — A20: Jinja for all UI → Jinja client pages + React staff app

**Was:** keep Jinja, HTML, CSS and small JavaScript for the whole UI (A01, section 1),
with "a wholesale SPA rewrite is unnecessary" (section 17) and OpenAPI-generated
frontend types as optional tooling, "not a requirement to replace Jinja with a
separate frontend application" (section 3).

**Now:** client-facing pages stay server-rendered with Jinja. Staff administration
becomes a React + TypeScript app built with Vite, served as static files by the
same FastAPI service on the same origin, talking to a JSON API under `/api/`. One
two-stage image (Node only at build time), one Cloud Run service, one deploy.
Sections 1, 3, 4, 11, 17, 18, 19, 23 and 24 updated; register row A20 added and
A01 narrowed to client pages.

**What changed the answer:** the staff side outgrew forms. Building the prototype's
Drive panel on the `drive` branch (connect flow, new-project modal, settings,
duplicate checks) showed how quickly modal state, validation and live feedback
pile up in hand-written JavaScript, and the next screen, a file manager with
drag-and-drop uploads, progress and multi-select, is exactly what component
frameworks and their ready-made components exist for. The best open-source file
manager found (SVAR, MIT) is React-only. Multi-tenancy itself did not force this;
the planned staff features did.

**Why not React everywhere:** client pages are read-only, opened from a shared link,
usually on a phone. Server-rendered HTML is faster there, simpler to brand per
office and straightforward for link previews. **Why not Next.js:** it adds a Node
server runtime next to Python for little benefit to this app. **Rejected for now,
not forever:** htmx/Alpine on Jinja; reconsider only if the staff app turns out
to need little more than forms.

**What it costs:** a JSON API with CSRF protection for every staff action (largely
needed anyway for uploads and progress), a build step, a second test toolchain,
and npm dependencies to keep updated.

---

## 2026-10-14 — A12: fixed batching window → trailing settle window

**Was:** a fixed 60-minute window starting with the first eligible publication.
Uploads at 10:00, 10:20 and 10:50 send at 11:00; an 11:05 upload starts the next
window.

**Now:** a trailing window — the batch is due once nothing new has been published
for 45 minutes, with a 2-hour maximum hold from the first event. Register row
A12, section 14, and the digest-semantics row in section 24 all updated.

**What changed the answer:** a drawing set is uploaded over tens of minutes, so a
fixed window splits one delivery session across two emails whenever the upload
straddles the boundary. The architect made one delivery; the client should get one
mail. The plan had already anticipated this alternative ("if offices prefer 'one
hour after the last upload', add a trailing window with a maximum wait cap") — this
promotes it from alternative to default.

A second property argued for it: the quiet period doubles as an undo window. An
upload into the wrong project, noticed and removed within 45 minutes, never
reaches the client. That matters more under automatic notification than it would
under a manual send.

**What it costs:** unbounded latency if the hold cap is ever removed or
misconfigured. The cap is not optional. The fixed window's one real advantage was
bounded latency by construction.

**Still open:** 45 minutes and 2 hours are guesses. Confirm with a pilot office.

---

## 2026-10-14 — notifications: architect-triggered → automatic

**Was:** the architect presses a button — a "publicar e avisar o cliente"
checkbox on publish, plus a standalone notify button. Recorded as decided in an
earlier planning document, before this register existed.

**Now:** detection is automatic, debounced by the window in A12 above.

**What changed the answer:** the product promise is that the architect keeps
working in Drive. A notify button means they finish in Drive and then go to a
second website to tell the client, so the step the client actually experiences is
the one most likely to be forgotten — and worse, the office then believes the
client was told. The argument *for* a button had been that automatic detection
spams, one drawing set being dozens of file events; that turned out to be a
batching problem, not a reason for manual control.

**Also rejected, and still rejected:** web push as the client channel. iOS Safari
will not deliver push to a browser tab — the user must add the site to their Home
Screen and open it from that icon, and the installed app and the browser are
separate subscription contexts with no workaround. A homeowner who visits twice a
month will not do that, so iOS clients would silently get nothing. Push also only
reaches people who have already visited and opted in, so it cannot announce a
first delivery. Email reaches everyone and needs no permission.

---

## 2026-10-13 — project metadata: Drive `appProperties` → PostgreSQL

**Was:** an earlier draft proposed moving project metadata out of a hand-edited
text file in Drive and into Drive `appProperties`.

**Now:** metadata lives in PostgreSQL (A03). Drive stays authoritative for files
and for the existence of folders. `appProperties` keeps one narrow job: opaque
operation and step markers written as recovery hints during provisioning
(section 10), never substantive metadata, never read in the hot path.

**What changed the answer:** two things. `appProperties` have tight size limits
and stage notes and project descriptions are free text that will outgrow them.
And a database exists anyway for tenants and auth — once it does, metadata there
costs nothing extra and buys ordering, filtering and cross-office admin views
that Drive cannot give without N API calls.

**Worth keeping straight:** the original fragility was never "metadata lives in
Drive". It was "metadata lives in a hand-edited text file keyed by folder name".
Both halves were the problem, which is why the fix is also two-part: a real
database, and keying by folder ID rather than by name.
