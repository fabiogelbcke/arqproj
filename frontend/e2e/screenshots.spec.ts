// Screenshots of the staff app for pull requests (`make screenshots PR=<n>`).
// Not part of `make e2e`: tagged @screenshots and run only on request. Uses the
// same setup as the browser tests (built app, fresh fictional database).
import { execFileSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

import { expect, type Page, test } from "@playwright/test";

import { E2E_ENV, OPERATOR, PORT } from "../playwright.config";
import { switchOn } from "./features";

const OUT = process.env.SCREENSHOTS_DIR ?? "screenshots";
// A fictional mark (a slanted square), like the prototype's logo.
const LOGO = Buffer.from(
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 27 29"><path d="M0 9 L18 0 L27 6 L27 20 L9 29 L4 21 Z" fill="#242629"/></svg>',
);
const SIZES = [
  { name: "desktop", width: 1280, height: 860 },
  { name: "phone", width: 390, height: 844 },
];

function invite(email: string, name = "Ana", role = "owner"): string {
  const output = execFileSync(
    "uv",
    ["run", "python", "-m", "backend.commands.staff", "add", "--tenant", "alinea", "--email", email,
     "--name", name, "--role", role],
    { cwd: "..", env: { ...process.env, ...E2E_ENV }, encoding: "utf-8" },
  );
  return output.match(/http\S+#token=\S+/)![0].replace(/:\d+\//, `:${PORT}/`);
}

/** Holds the requests `match` picks until the returned release is called: a
 *  save or an upload shot while it runs. The rest go on as usual. Released
 *  with `false`, the held ones fail instead, so nothing is saved. */
async function hold(page: Page, url: string, match: (method: string) => boolean = () => true) {
  let release: (send: boolean) => void = () => undefined;
  const waiting = new Promise<boolean>((resolve) => (release = resolve));
  await page.route(url, async (route) => {
    if (!match(route.request().method())) return route.continue();
    const send = await waiting;
    await (send ? route.continue() : route.abort()).catch(() => undefined); // the page may have moved on
  });
  return async (send = true) => {
    release(send);
    await page.unroute(url);
  };
}

/** The whole page; a dialog is shot as the screen shows it (it covers the screen, not the page). */
async function shoot(page: Page, name: string, theme: "light" | "dark" = "light") {
  await page.evaluate((t) => (document.documentElement.dataset.theme = t), theme);
  const dialog = (await page.getByRole("dialog").count()) > 0;
  for (const size of SIZES) {
    await page.setViewportSize(size);
    await page.screenshot({
      path: `${OUT}/${name}-${size.name}${theme === "dark" ? "-dark" : ""}.png`,
      fullPage: !dialog,
      animations: "disabled", // a dialog or menu still fading in is shot finished, whatever the test forgot
    });
  }
}

test("@screenshots owner signup", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  mkdirSync(OUT, { recursive: true });
  const output = execFileSync(
    "uv",
    ["run", "python", "-m", "backend.commands.staff", "owner-link", "--tenant", "alinea"],
    { cwd: "..", env: { ...process.env, ...E2E_ENV }, encoding: "utf-8" },
  );
  await page.goto(output.match(/http\S+#token=\S+/)![0].replace(/:\d+\//, `:${PORT}/`));
  await page.getByRole("heading", { name: "Criar a conta de proprietário do Alinea (dev)" }).waitFor();
  await shoot(page, "02b-criar-proprietario");
  await shoot(page, "02b-criar-proprietario", "dark");
});

test("@screenshots staff app", async ({ page, browser }) => {
  test.setTimeout(90_000); // one long walk through every screen; the default 30 s is close
  await page.emulateMedia({ reducedMotion: "reduce" }); // no half-faded dialogs
  mkdirSync(OUT, { recursive: true });
  await page.goto("/painel/entrar");
  await page.getByRole("heading", { name: "Entrar" }).waitFor();
  await shoot(page, "01-entrar");

  await page.getByRole("link", { name: "Esqueceu a senha?" }).click();
  await page.getByRole("heading", { name: "Esqueceu a senha?" }).waitFor();
  await shoot(page, "01b-esqueci-a-senha");
  await page.getByLabel("E-mail").fill("ana@alinea.example");
  await page.getByRole("button", { name: "Enviar link" }).click();
  await page.getByRole("heading", { name: "Confira seu e-mail" }).waitFor();
  await shoot(page, "01c-link-enviado");

  await page.goto(invite("screens@alinea.example"));
  await page.getByRole("heading", { name: "Escolha sua senha" }).waitFor();
  await shoot(page, "02-definir-senha");
  await page.setViewportSize(SIZES[0]!);
  await page.getByLabel("Nova senha").fill("senha-das-capturas");
  await page.getByLabel("Repita a senha").fill("senha-das-capturas");
  await page.getByRole("button", { name: "Salvar senha e entrar" }).click();

  await page.getByRole("heading", { name: "Projetos" }).waitFor();

  // A fictional logo, so the header shows one.
  await page.goto("/painel/configuracoes/escritorio");
  await page.getByRole("button", { name: "Escolher imagem", exact: true }).waitFor();
  await page.locator('input[type="file"]').first().setInputFiles({ name: "logo.svg", mimeType: "image/svg+xml", buffer: LOGO });
  // Cropped first, its empty margins trimmed already.
  await page.getByText("Assim ele aparece no topo das páginas").waitFor();
  await shoot(page, "04b-recortar-logo");
  await page.getByRole("button", { name: "Usar recorte" }).click();
  await page.getByText("Logo atualizado.").waitFor();
  await page.goto("/painel");
  await page.getByRole("heading", { name: "Projetos" }).waitFor();
  await page.locator("header img").first().waitFor(); // the logo (light and dark copies)
  await page.getByRole("region", { name: "Em andamento" }).waitFor(); // the projects, loaded
  await shoot(page, "03-projetos");
  await shoot(page, "03-projetos", "dark");
  // An archived project, opened from "Arquivados" with its one action, and put back.
  await page.getByRole("button", { name: "Opções do projeto Casa das Oliveiras" }).click();
  await page.getByRole("menuitem", { name: "Arquivar projeto" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Arquivar" }).click();
  await page.getByRole("button", { name: "Arquivados (1)" }).click();
  await page.getByRole("button", { name: "Opções do projeto Casa das Oliveiras" }).click();
  await page.getByRole("menuitem", { name: "Desarquivar projeto" }).waitFor();
  await shoot(page, "03c-projetos-arquivados");
  await page.getByRole("menuitem", { name: "Desarquivar projeto" }).click();
  await page.getByRole("button", { name: /^Arquivados/ }).waitFor({ state: "detached" });
  // An iPad, upright and sideways: "Novo projeto" stays on the search's row.
  for (const tablet of [{ name: "ipad", width: 820, height: 1180 }, { name: "ipad-wide", width: 1180, height: 820 }]) {
    await page.setViewportSize(tablet);
    await page.screenshot({ path: `${OUT}/03-projetos-${tablet.name}.png` });
  }
  await page.setViewportSize(SIZES[0]!);
  // Drive disconnected ("Desconectar"): the projects hidden behind the empty state.
  await page.route("**/api/drive", (route) =>
    route.fulfill({
      json: { kind: "google", writer_status: "none", reader_status: "ok", account_email: "ana@alinea.example",
              folder_url: null, can_manage: true, has_folder: true },
    }),
  );
  await page.reload();
  await page.getByRole("region", { name: "Google Drive desconectado" }).waitFor();
  await shoot(page, "03g-drive-desconectado");
  await page.unroute("**/api/drive");
  await page.reload();
  await page.getByRole("region", { name: "Em andamento" }).waitFor();
  // Phones: the ☰ menu, open (a phone-only screen).
  await page.evaluate(() => (document.documentElement.dataset.theme = "light"));
  await page.setViewportSize(SIZES[1]!);
  await page.getByRole("button", { name: "Menu" }).click();
  await page.getByRole("dialog", { name: "Menu" }).waitFor();
  await page.screenshot({ path: `${OUT}/03e-menu-phone.png` });
  await page.keyboard.press("Escape");
  await page.setViewportSize(SIZES[0]!);
  await page.getByRole("button", { name: "Novo projeto" }).click();
  await page.getByLabel("Nome do projeto").fill("Casa do Lago");
  await page.getByLabel("Cliente").fill("Família Souza");
  await shoot(page, "03b-novo-projeto");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Opções do projeto Casa Jardim" }).click();
  await page.getByRole("menu").waitFor();
  await shoot(page, "03f-menu-do-projeto");
  await page.getByRole("menuitem", { name: /^(Adicionar|Trocar) foto$/ }).click();
  const picker = page.getByRole("dialog", { name: "Escolher foto de capa" });
  await expect(picker.getByRole("button", { name: "Foto 1", exact: true })).toBeVisible();
  await page.waitForFunction(() => [...document.querySelectorAll("[role=dialog] img")].slice(0, 9).every((img) => (img as HTMLImageElement).complete));
  await shoot(page, "03j-escolher-capa");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Opções do projeto Casa Jardim" }).click();
  await page.getByRole("menuitem", { name: "Configurações do projeto" }).click();
  await page.getByRole("dialog", { name: "Projeto" }).waitFor();
  await shoot(page, "03c-projeto");
  const newEmail = page.getByLabel("Novo e-mail");
  await newEmail.fill("lucia.oliveira@exemplo.com.br");
  await newEmail.press("Enter");
  await newEmail.fill("pedro.oliveira@exemplo.com.br");
  await newEmail.press("Enter");
  await newEmail.scrollIntoViewIfNeeded();
  await shoot(page, "03d-projeto-emails");
  // Saving: a spinner in Salvar, the rest held still until it answers.
  const saved = await hold(page, "**/api/projects/*", (method) => method === "PATCH");
  await page.getByRole("dialog", { name: "Projeto" }).getByRole("button", { name: "Salvar", exact: true }).click();
  await page.getByRole("dialog", { name: "Projeto" }).getByRole("progressbar", { name: "Aguarde…" }).waitFor();
  await shoot(page, "03e-projeto-salvando");
  await saved(false); // not saved: the screens after this one stay as they were
  await page.getByRole("dialog", { name: "Projeto" }).getByRole("progressbar").waitFor({ state: "detached" });
  await page.keyboard.press("Escape");
  await page.getByRole("dialog", { name: "Projeto" }).waitFor({ state: "detached" });

  await page.goto("/painel/configuracoes/escritorio");
  await page.getByLabel(/Nome do escritório/).waitFor();
  await shoot(page, "04-configuracoes-escritorio");

  await page.goto("/painel/configuracoes/drive");
  await page.getByRole("heading", { name: "Armazenamento" }).waitFor();
  await shoot(page, "05-configuracoes-drive");

  await page.goto("/painel/configuracoes/equipe");
  await page.getByRole("button", { name: "Convidar pessoa" }).waitFor();
  await shoot(page, "05b-configuracoes-equipe");
  await page.getByRole("button", { name: "Convidar pessoa" }).click();
  await page.getByRole("dialog").waitFor();
  await shoot(page, "05c-convidar-pessoa");
  await page.keyboard.press("Escape");

  // The shared link's page (a new device, not signed in), then the code screen.
  const joinLink = await page.evaluate(async () => {
    const me = await (await fetch("/api/me")).json();
    const made = await fetch("/api/team/join-link", { method: "POST", headers: { "X-CSRF-Token": me.csrf_token } });
    return (await made.json()).link as string;
  });
  const joining = await (await browser.newContext()).newPage();
  await joining.emulateMedia({ reducedMotion: "reduce" });
  await joining.goto(joinLink.replace(/:\d+\//, `:${PORT}/`));
  await joining.getByRole("heading", { name: "Entrar na equipe do Alinea (dev)" }).waitFor();
  await shoot(joining, "05d-entrar-na-equipe");
  await joining.setViewportSize(SIZES[0]!);
  await joining.getByLabel("Nome").fill("Caio Reis");
  await joining.getByLabel("E-mail").fill("caio.reis@exemplo.com.br");
  await joining.getByLabel("Nova senha").fill("senha-das-capturas");
  await joining.getByLabel("Repita a senha").fill("senha-das-capturas");
  await joining.getByRole("button", { name: "Criar conta" }).click();
  await joining.getByRole("heading", { name: "Confirme seu e-mail" }).waitFor();
  await shoot(joining, "05e-confirmar-email");
  await joining.getByRole("button", { name: "Corrigir e-mail" }).click();
  await shoot(joining, "05f-corrigir-email");
  await joining.context().close();
  await page.reload();
  await page.getByText("E-mail não confirmado").waitFor();
  await shoot(page, "05g-equipe-nao-confirmado");
  // "Minha conta": the person's own name and password.
  await page.goto("/painel/conta");
  await page.getByRole("heading", { level: 1, name: "Minha conta" }).waitFor();
  await shoot(page, "05h-minha-conta");

  // The client's page (no sign-in needed; the staff session doesn't change it).
  await page.setViewportSize(SIZES[0]!);
  await page.goto("/casa-jardim");
  // A new account's first project page: the tour, in edit mode. Then closed (seen)
  // and back to the client's view.
  const tour = page.locator(".driver-popover");
  await tour.waitFor();
  await page.waitForTimeout(400); // its fade-in
  await shoot(page, "06i-tour");
  await tour.getByRole("button", { name: /Próximo/ }).click();
  await page.waitForTimeout(400);
  await shoot(page, "06j-tour-lapis");
  const seen = page.waitForResponse((r) => r.url().endsWith("/api/me/tour-seen"));
  await page.keyboard.press("Escape");
  await seen;
  await page.setViewportSize(SIZES[0]!);
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Ver como cliente" }).click();
  await page.getByRole("heading", { name: "Etapas do projeto" }).waitFor();
  await shoot(page, "06-pagina-do-cliente");
  await shoot(page, "06-pagina-do-cliente", "dark");
  // The example project (plan section 16) has the cover band on (A40): the
  // opening on a band made from the cover. Its explore tour closed first.
  const example = await browser.newPage();
  await example.emulateMedia({ reducedMotion: "reduce" });
  await example.goto("/tour-projeto");
  await example.locator(".driver-popover").waitFor();
  await example.keyboard.press("Escape");
  await example.locator(".project-opening__backdrop img").waitFor();
  await example.getByRole("heading", { name: "Etapas do projeto" }).waitFor();
  await shoot(example, "06v-exemplo-faixa-da-capa");
  await shoot(example, "06v-exemplo-faixa-da-capa", "dark");
  await example.close();
  // Drive disconnected: the page is offline (staff are told to reconnect).
  await page.route("**/api/pages/casa-jardim", (route) =>
    route.fulfill({ status: 503, json: { error: "page_unavailable" } }),
  );
  await page.reload();
  await page.getByRole("heading", { name: "Página indisponível" }).waitFor();
  await shoot(page, "06k-pagina-indisponivel");
  await page.unroute("**/api/pages/casa-jardim");
  await page.reload();
  await page.getByRole("heading", { name: "Etapas do projeto" }).waitFor();
  // The file tools: the list view, then a file's preview.
  await page.setViewportSize(SIZES[0]!);
  await page.getByRole("button", { name: "Visualizar em lista" }).first().click();
  await shoot(page, "06d-arquivos-em-lista");
  await page.getByRole("button", { name: "Visualizar miniaturas" }).first().click();
  await page.getByRole("button", { name: "Abrir Plantas.pdf" }).click();
  await page.getByRole("dialog").waitFor();
  await shoot(page, "06e-pre-visualizacao");
  await page.getByRole("button", { name: "Fechar" }).click();
  // A file's versions (A25): "Plantas.pdf" and "Plantas v2.pdf" in the seed.
  await page.getByRole("button", { name: "2 versões" }).click();
  await page.getByRole("dialog", { name: "Plantas.pdf" }).waitFor();
  await shoot(page, "06n-versoes");
  await page.getByRole("dialog").getByRole("button", { name: "Fechar" }).click();
  await page.setViewportSize(SIZES[0]!);
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Editar" }).click();
  await page.getByRole("button", { name: "Editar reunião" }).click();
  await page.locator(".project-status__meeting form").waitFor(); // the editor, loaded
  await shoot(page, "06b-pagina-editando");
  // The cover in edit mode: its place, to add one, or "Trocar capa" on it.
  await page.locator(".project-status__meeting form").getByRole("button", { name: "Cancelar" }).click();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.locator(".cover-empty, .cover-actions").first().waitFor();
  await shoot(page, "06h-capa-editando");
  // A file's menu (A34), moving it to another stage.
  await page.goto("/casa-jardim");
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Editar" }).click();
  await page.getByRole("button", { name: "Ações para Plantas.pdf" }).click();
  await page.getByRole("menuitem", { name: /Enviar nova versão/ }).waitFor();
  await shoot(page, "06l-menu-do-arquivo"); // "Enviar nova versão" first (A25)
  await page.getByRole("menuitem", { name: "Mover para…" }).click();
  await page.getByRole("menu", { name: /^Mover/ }).waitFor();
  await shoot(page, "06f-mover-arquivo");
  // A file named like one already in the stage: "É uma nova versão?" (A25). Closed
  // unanswered, so nothing is sent.
  await page.keyboard.press("Escape");
  await page
    .locator("#stage-2")
    .getByLabel("escolha no computador")
    .setInputFiles({ name: "Plantas.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4") });
  await page.getByRole("alertdialog", { name: "É uma nova versão?" }).waitFor();
  await shoot(page, "06m-nova-versao");
  await page.keyboard.press("Escape");

  // A before-and-after comparison (A46): the "+" card's menu, its dialog, the card
  // on the page and its slider.
  switchOn("before_after"); // a feature switched on per office (A40)
  await page.reload();
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Editar" }).click();
  const stage = page.locator("#stage-2");
  await stage.getByRole("button", { name: "Adicionar à etapa" }).click();
  await stage.getByRole("menuitem", { name: /Comparação antes e depois/ }).waitFor();
  await shoot(page, "06x-comparacao-menu");
  await stage.getByRole("menuitem", { name: /Comparação antes e depois/ }).click();
  const comparing = page.getByRole("dialog", { name: "Comparação antes e depois" });
  await comparing.getByRole("button", { name: "Renomear “Antes”" }).waitFor();
  await shoot(page, "06x-comparacao-vazia");
  const images = join(import.meta.dirname, "../src/client/example/images");
  await comparing.getByLabel("Escolher a imagem “Antes”").setInputFiles(join(images, "fachada-estudo-exemplo.jpg"));
  await comparing.getByLabel("Escolher a imagem “Depois”").setInputFiles(join(images, "fachada-exemplo.jpg"));
  await comparing.getByRole("textbox", { name: "Nome da comparação" }).fill("Fachada");
  for (const [side, label] of [["Antes", "Estudo"], ["Depois", "Render"]]) {
    await comparing.getByRole("button", { name: `Renomear “${side}”` }).click();
    await comparing.getByRole("textbox", { name: `Rótulo de “${side}”` }).fill(label!);
    await comparing.getByRole("textbox", { name: `Rótulo de “${side}”` }).press("Enter");
  }
  await shoot(page, "06x-comparacao-nova");
  // Sending: the upload bar (ui/ProgressBar) with its words and percentage.
  let puts = 0; // the "before" image goes; the "after" one waits, so the bar stops part way
  const uploaded = await hold(page, "**/*", (method) => method === "PUT" && ++puts === 2);
  await comparing.getByRole("button", { name: "Enviar comparação" }).click();
  await comparing.getByText(/^[1-9]\d?%$/).waitFor();
  await shoot(page, "06x-comparacao-enviando");
  await uploaded();
  await stage.getByRole("button", { name: "Abrir Fachada" }).waitFor();
  await page.setViewportSize(SIZES[0]!);
  await stage.getByRole("button", { name: "Abrir Fachada" }).scrollIntoViewIfNeeded();
  await shoot(page, "06x-comparacao-na-etapa");
  await stage.getByRole("button", { name: "Abrir Fachada" }).click();
  await page.getByRole("dialog", { name: "Fachada" }).getByRole("slider").waitFor();
  await shoot(page, "06x-comparacao-aberta");
  await shoot(page, "06x-comparacao-aberta", "dark");
  await page.keyboard.press("Escape");

  // Comments (A49): a stage's conversation, and a file's under its preview.
  switchOn("comments");
  await page.reload();
  const talk = page.locator("#stage-2");
  await talk.getByRole("button", { name: "Comentar" }).click();
  const stageThread = talk.getByRole("region", { name: /^Comentários sobre / });
  for (const text of ["Enviamos a revisão da planta com a varanda ampliada.", "Confirmem se a escada pode ficar junto à parede norte."]) {
    await stageThread.getByLabel("Seu comentário").fill(text);
    await stageThread.getByRole("button", { name: "Enviar comentário" }).click();
    await stageThread.getByRole("listitem").filter({ hasText: text }).waitFor();
  }
  await stageThread.scrollIntoViewIfNeeded();
  await shoot(page, "06y-comentarios-etapa");
  await talk.getByRole("button", { name: "Abrir Fachada" }).click();
  const fileThread = page.getByRole("dialog", { name: "Fachada" }).getByRole("region", { name: "Comentários sobre Fachada" });
  await fileThread.getByLabel("Seu comentário").fill("O render já considera o brise de madeira.");
  await fileThread.getByRole("button", { name: "Enviar comentário" }).click();
  await fileThread.getByText("O render já considera o brise de madeira.").waitFor();
  await shoot(page, "06y-comentarios-arquivo");
  await shoot(page, "06y-comentarios-arquivo", "dark");
  await page.keyboard.press("Escape");

  // Details are added from a menu (no select marking its placeholder as chosen).
  await page.goto("/casa-jardim");
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Editar" }).click();
  await page.getByRole("button", { name: "Editar informações" }).click();
  await page.getByRole("button", { name: "Adicionar detalhes" }).click();
  await page.getByRole("menu").waitFor();
  await shoot(page, "06o-adicionar-informacao");
  await page.keyboard.press("Escape");

  // A note to the client is news for "Atualizações" (A28): seen as a visitor.
  await page.goto("/casa-jardim");
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Editar" }).click();
  await page.locator("#stage-2").getByRole("button", { name: "Recado para o cliente" }).click();
  // "Recado para o cliente" opens the stage's "Editar etapa": its name, note, uploads and remove.
  await page.getByLabel("Recado da etapa").fill("As plantas da sala estão prontas para a sua revisão.");
  await page.locator("#stage-2").scrollIntoViewIfNeeded();
  await shoot(page, "06i-etapa-editando");
  await page.locator("#stage-2").getByRole("button", { name: "Salvar" }).click();
  await page.locator("#stage-2").getByText("As plantas da sala estão prontas para a sua revisão.").waitFor();
  // "Reordenar etapas": the whole row drags (a hold on a phone).
  await page.goto("/casa-jardim");
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Editar" }).click();
  await page.getByRole("button", { name: "Reordenar etapas" }).click();
  await page.getByRole("dialog", { name: "Reordenar etapas" }).waitFor();
  await page.locator(".stage-order__row").nth(1).hover();
  await shoot(page, "06q-reordenar-etapas");
  await page.keyboard.press("Escape");
  // "Adicionar etapa", naming one of the office's own: Adicionar beside Cancelar.
  await page.goto("/casa-jardim");
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Editar" }).click();
  await page.getByRole("button", { name: "+ Adicionar etapa" }).click();
  await page.locator(".add-stage select").selectOption({ label: "Etapa personalizada…" });
  await page.getByLabel("Nome da etapa").fill("Visita técnica");
  await page.locator(".add-stage").scrollIntoViewIfNeeded();
  await shoot(page, "06r-adicionar-etapa");
  await page.locator(".add-stage").getByRole("button", { name: "Cancelar" }).click();
  // A stage's sections: a new one, empty, with its own drop area (staff only).
  const closed = page.locator("#stage-2").getByRole("button", { name: /^Abrir etapa/ });
  if (await closed.count()) await closed.click();
  await page.locator("#stage-2").getByRole("button", { name: "+ Nova seção" }).click();
  await page.locator("#stage-2").getByLabel("Nome da seção").fill("Plantas executivas");
  await page.keyboard.press("Enter");
  await page.locator("#stage-2").getByRole("button", { name: "+ Nova seção" }).waitFor(); // saved
  await page.locator("#stage-2").getByRole("heading", { name: "Plantas executivas" }).scrollIntoViewIfNeeded();
  await shoot(page, "06s-nova-secao");
  // A section's "⋯": hiding it says its files stay in Drive (A31).
  await page.locator("#stage-2").getByRole("button", { name: "Ações da seção Plantas executivas" }).click();
  await page.getByRole("menuitem", { name: /Ocultar seção/ }).click();
  await page.getByRole("alertdialog", { name: /Ocultar a seção/ }).waitFor();
  await shoot(page, "06t-ocultar-secao");
  await page.keyboard.press("Escape");
  // Reopening a stage says the client will be emailed (A32), as completing does.
  await page.goto("/casa-jardim");
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Editar" }).click();
  await page.getByRole("button", { name: "Abrir etapa Levantamento" }).click(); // completed in the seed
  await page.getByRole("button", { name: "Reabrir etapa" }).click();
  const reopen = page.getByRole("alertdialog", { name: "Reabrir “Levantamento”?" });
  await reopen.waitFor();
  await shoot(page, "06p-reabrir-etapa");
  const reopened = await hold(page, "**/stages/*/completion");
  await reopen.getByRole("button", { name: "Reabrir etapa" }).click();
  await reopen.getByRole("progressbar", { name: "Aguarde…" }).waitFor();
  await shoot(page, "06p-reabrir-etapa-confirmando");
  await reopened();
  await reopen.waitFor({ state: "detached" });
  const visitor = await browser.newPage();
  await visitor.emulateMedia({ reducedMotion: "reduce" });
  await visitor.goto("/casa-jardim");
  // The note, the stage reopened above ("Etapa reaberta"), and the office's comments
  // on a stage and on a file (A49).
  await visitor.getByLabel(/Últimas atualizações, 4 não lidas/).click();
  await visitor.getByRole("region", { name: "Últimas atualizações" }).waitFor();
  await shoot(visitor, "06c-atualizacoes");
  await visitor.keyboard.press("Escape");
  // The sign-up box where the office has WhatsApp (A47): one box, WhatsApp first.
  await visitor.route("**/api/pages/casa-jardim", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), whatsapp: true } });
  });
  await visitor.reload();
  await visitor.getByRole("region", { name: "Receber atualizações" }).waitFor();
  await shoot(visitor, "06w-receber-atualizacoes");
  await visitor.unroute("**/api/pages/casa-jardim");
  await visitor.reload();
  await visitor.getByRole("heading", { name: "Etapas do projeto" }).waitFor();

  // Sharing files by link (A37): from a stage, its files ticked; then the link;
  // then the supplier's page it opens.
  await visitor.getByRole("button", { name: /^Compartilhar arquivos de / }).first().click();
  const share = visitor.getByRole("dialog", { name: "Compartilhar arquivos" });
  await share.waitFor();
  await share.getByLabel("Para quem? (Opcional)").fill("Marcenaria Silva");
  await shoot(visitor, "09-compartilhar-arquivos");
  await share.getByRole("button", { name: "Gerar link" }).click();
  const ready = visitor.getByRole("dialog", { name: "Link pronto" });
  await ready.waitFor();
  await shoot(visitor, "09b-link-pronto");
  const url = await ready.getByLabel("Link para compartilhar").inputValue();
  await visitor.goto(new URL(url).pathname);
  await visitor.getByRole("heading", { name: "Arquivos compartilhados" }).waitFor();
  await shoot(visitor, "09c-pagina-do-fornecedor");
  await shoot(visitor, "09c-pagina-do-fornecedor", "dark");
  // Back on the project, this device's link is listed.
  await visitor.goto("/casa-jardim");
  await visitor.getByRole("button", { name: "Compartilhar arquivos", exact: true }).click();
  await visitor.getByRole("tab", { name: /^Links criados/ }).click();
  await visitor.getByRole("region", { name: "Links criados neste dispositivo" }).getByText("Marcenaria Silva").waitFor();
  await shoot(visitor, "09d-links-do-dispositivo");
  await visitor.keyboard.press("Escape");
  // A link with a password: the supplier types it first.
  await visitor.getByRole("button", { name: /^Compartilhar arquivos de / }).first().click();
  const locked = visitor.getByRole("dialog", { name: "Compartilhar arquivos" });
  await locked.getByLabel("Senha (opcional)").fill("marcenaria");
  await locked.getByRole("button", { name: "Gerar link" }).click();
  const lockedUrl = await visitor.getByRole("dialog", { name: "Link pronto" }).getByLabel("Link para compartilhar").inputValue();
  await visitor.goto(new URL(lockedUrl).pathname);
  await visitor.getByRole("heading", { name: "Arquivos protegidos" }).waitFor();
  await shoot(visitor, "09f-link-com-senha");
  // Staff see every link of the project, the dialog above the staff bar.
  await page.goto("/casa-jardim");
  await page.getByRole("button", { name: "Compartilhar arquivos", exact: true }).click();
  await page.getByRole("tab", { name: /^Links criados/ }).click();
  await page.getByRole("region", { name: "Links deste projeto" }).getByText("Marcenaria Silva").waitFor();
  await shoot(page, "09e-links-do-projeto");
  await page.keyboard.press("Escape");

  // The example project (plan section 16): its explore tour, then the page.
  await visitor.goto("/tour-projeto");
  const explore = visitor.locator(".driver-popover");
  await explore.waitFor();
  await visitor.waitForTimeout(400); // its fade-in
  await shoot(visitor, "07-exemplo-tour");
  await explore.getByRole("button", { name: "Pular" }).click();
  await shoot(visitor, "07b-projeto-de-exemplo");
  await visitor.close();
});

// The preview page (plan section 18, "Visual variants"): the panel, then the page
// alone in a few combinations, by the same addresses a person would share.
test("@screenshots preview page", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  mkdirSync(OUT, { recursive: true });
  await page.goto("/painel/previa?width=phone&meeting=long&longNames=1");
  await page.frameLocator("iframe").getByRole("heading", { level: 1 }).waitFor();
  for (const size of SIZES) {
    await page.setViewportSize(size);
    await page.screenshot({ path: `${OUT}/08-previa-painel-${size.name}.png` });
  }
  const combinations = {
    "08b-previa-sem-capa-nomes-longos": "cover=0&longNames=1&files=6&meeting=long",
    "08c-previa-minima": "cover=0&description=none&meeting=none&stages=1&files=0",
    "08d-previa-equipe-sem-emails": "view=staff&emails=0&description=short",
  };
  for (const [name, query] of Object.entries(combinations)) {
    await page.goto(`/painel/previa?frame&${query}`);
    await page.getByRole("heading", { level: 1 }).waitFor();
    await shoot(page, name);
  }
});

test("@screenshots operator dashboard", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" }); // no half-faded dialogs
  mkdirSync(OUT, { recursive: true });
  const unio = `http://localhost:${PORT}`;
  await page.goto(`${unio}/admin`);
  await page.getByRole("button", { name: "Entrar com Google" }).waitFor();
  await shoot(page, "10-operacao-entrar");
  await page.getByLabel(/E-mail autorizado/).fill(OPERATOR);
  await page.getByRole("button", { name: "Entrar", exact: true }).click();
  await page.getByRole("table").waitFor();
  await shoot(page, "10b-operacao-escritorios");
  await page.getByRole("button", { name: "Criar escritório", exact: true }).click();
  await page.getByLabel("Nome do escritório").fill("Ateliê Horizonte");
  await page.getByLabel("Endereço do escritório no Unio", { exact: true }).fill("horizonte");
  await shoot(page, "10d-operacao-criar");
  await page.keyboard.press("Escape");
  // A link for someone to create their own office (A38), and its page.
  await page.getByRole("button", { name: "Link para criar escritório" }).click();
  await page.getByRole("button", { name: "Gerar link" }).click();
  const link = await page.getByRole("textbox", { name: "Link para criar escritório" }).inputValue();
  await shoot(page, "10f-operacao-link-criar");
  await page.keyboard.press("Escape");
  const signup = await page.context().newPage();
  await signup.goto(`${unio}/criar-escritorio#${link.split("#")[1]}`);
  await signup.getByLabel(/Nome do escritório/).fill("Estúdio Ipê");
  await signup.getByText("Disponível").waitFor();
  await shoot(signup, "11-criar-escritorio");
  await signup.close();
  await page.getByRole("link", { name: "Alinea (dev)" }).click();
  await page.getByRole("heading", { name: "Equipe" }).waitFor();
  await page.getByRole("button", { name: "Carregar estatísticas de arquivos" }).click();
  await page.getByText("PDF", { exact: true }).waitFor();
  await shoot(page, "10c-operacao-escritorio");
  await page.getByRole("button", { name: "Suspender", exact: true }).click();
  await shoot(page, "10e-operacao-suspender");
  await page.setViewportSize(SIZES[0]!);
  await page.keyboard.press("Escape");
  // The site's types and stages (A44): the list, one type, and the warning before
  // a change that reaches existing projects (gone back from, nothing saved).
  await page.getByRole("link", { name: "Configurações" }).click();
  await page.getByText("Visualização Arquitetônica").waitFor();
  await shoot(page, "10g-configuracoes-tipos");
  await page.setViewportSize(SIZES[0]!);
  await page.getByRole("link", { name: "Editar Projeto Arquitetônico" }).click();
  await page.getByRole("heading", { name: "Projeto Arquitetônico" }).waitFor();
  await shoot(page, "10h-configuracoes-tipo");
  await page.setViewportSize(SIZES[0]!);
  const name = page.getByLabel("Português").first();
  await name.fill("Projeto de Arquitetura");
  await page.getByRole("button", { name: "Salvar alterações" }).click();
  await page.getByRole("alertdialog").waitFor();
  await shoot(page, "10i-configuracoes-aviso");
  await page.setViewportSize(SIZES[0]!);
  await page.getByRole("button", { name: "Voltar e revisar" }).click();
  await page.getByRole("link", { name: "Etapas" }).click();
  await page.getByText("Entrega Final").waitFor();
  await shoot(page, "10j-configuracoes-etapas");
});

test("@screenshots support access", async ({ page }) => {
  // A43: the dashboard's entry, then the office's painel in a support session.
  await page.emulateMedia({ reducedMotion: "reduce" });
  mkdirSync(OUT, { recursive: true });
  await page.goto(`http://localhost:${PORT}/admin`);
  await page.getByLabel(/E-mail autorizado/).fill(OPERATOR);
  await page.getByRole("button", { name: "Entrar", exact: true }).click();
  await page.getByRole("link", { name: "Alinea (dev)" }).click();
  await page.getByRole("button", { name: "Entrar como administrador(a)" }).click();
  await shoot(page, "10g-operacao-suporte-perguntar");
  await page.getByRole("button", { name: "Confirmar" }).click();
  await page.getByRole("link", { name: "Abrir o painel do escritório" }).waitFor();
  await shoot(page, "10h-operacao-suporte-link");
  // The dev server's port in the link, as the other one-time links: this run's instead.
  const entry = page.getByRole("link", { name: "Abrir o painel do escritório" });
  await expect(entry).toHaveAttribute("target", "_blank");
  const painel = await page.context().newPage();
  await painel.goto((await entry.getAttribute("href"))!.replace(/:\d+\//, `:${PORT}/`));
  await painel.emulateMedia({ reducedMotion: "reduce" });
  await painel.getByRole("region", { name: "Em andamento" }).waitFor();
  await shoot(painel, "12-suporte-painel");
  await shoot(painel, "12-suporte-painel", "dark");
});

test("@screenshots project members", async ({ page }) => {
  test.setTimeout(90_000);
  // Switched on for Alinea from the operator dashboard (A40), then used (A41).
  await page.emulateMedia({ reducedMotion: "reduce" });
  mkdirSync(OUT, { recursive: true });
  await page.goto(`http://localhost:${PORT}/admin`);
  await page.getByLabel(/E-mail autorizado/).fill(OPERATOR);
  await page.getByRole("button", { name: "Entrar", exact: true }).click();
  await page.getByRole("link", { name: "Alinea (dev)" }).click();
  const features = page.getByRole("region", { name: "Funções em teste" });
  const members = features.getByRole("listitem").filter({ hasText: "Equipe do projeto" });
  await members.locator("label").click(); // the switch (its input is hidden behind it)
  await members.getByText("Ativada", { exact: true }).waitFor();
  await features.scrollIntoViewIfNeeded();
  await shoot(page, "10f-operacao-funcoes");

  invite("pedro@alinea.example", "Pedro Lima", "member");
  await page.goto(invite("equipe@alinea.example", "Ana Souza"));
  await page.getByLabel("Nova senha").fill("senha-das-capturas");
  await page.getByLabel("Repita a senha").fill("senha-das-capturas");
  await page.getByRole("button", { name: "Salvar senha e entrar" }).click();
  await page.getByRole("region", { name: "Em andamento" }).waitFor();
  for (const [project, people] of [["Casa Jardim", ["Ana Souza", "Pedro Lima"]], ["Apartamento Atlântico", ["Pedro Lima"]]] as const) {
    await page.setViewportSize(SIZES[0]!);
    await page.getByRole("button", { name: `Opções do projeto ${project}` }).click();
    await page.getByRole("menuitem", { name: "Configurações do projeto" }).click();
    const dialog = page.getByRole("dialog", { name: "Projeto" });
    const team = dialog.getByRole("group", { name: "Equipe do projeto" });
    for (const person of people) await team.getByRole("checkbox", { name: person }).check({ force: true });
    if (project === "Casa Jardim") {
      await team.scrollIntoViewIfNeeded();
      await shoot(page, "03h-projeto-equipe");
      await page.setViewportSize(SIZES[0]!);
    }
    await dialog.getByRole("button", { name: "Salvar" }).click();
    await dialog.waitFor({ state: "hidden" });
  }
  await page.getByRole("radiogroup", { name: "Responsável" }).getByRole("radio", { name: "Meus projetos" }).click({ force: true });
  await page.getByRole("region", { name: "Em andamento" }).waitFor();
  await shoot(page, "03i-meus-projetos");
  await page.setViewportSize(SIZES[0]!); // shoot() leaves the phone's size
  await page.goto("/casa-jardim");
  // The tour closed, then the page as the client sees it.
  await page.locator(".driver-popover").waitFor();
  const seen = page.waitForResponse((r) => r.url().endsWith("/api/me/tour-seen"));
  await page.keyboard.press("Escape");
  await seen;
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Ver como cliente" }).click();
  await page.getByText("Responsáveis").filter({ visible: true }).first().waitFor();
  await shoot(page, "06u-responsaveis");
});

test("@screenshots proposals", async ({ page }) => {
  test.setTimeout(120_000);
  // Switched on for Alinea (A40), then a proposal from start to project (A42).
  await page.emulateMedia({ reducedMotion: "reduce" });
  mkdirSync(OUT, { recursive: true });
  await page.goto(`http://localhost:${PORT}/admin`);
  await page.getByLabel(/E-mail autorizado/).fill(OPERATOR);
  await page.getByRole("button", { name: "Entrar", exact: true }).click();
  await page.getByRole("link", { name: "Alinea (dev)" }).click();
  const proposals = page.getByRole("region", { name: "Funções em teste" }).getByRole("listitem").filter({ hasText: "Propostas" });
  await proposals.locator("label").click();
  await proposals.getByText("Ativada", { exact: true }).waitFor();

  await page.goto(invite("propostas@alinea.example", "Laura Mendes"));
  await page.getByLabel("Nova senha").fill("senha-das-capturas");
  await page.getByLabel("Repita a senha").fill("senha-das-capturas");
  await page.getByRole("button", { name: "Salvar senha e entrar" }).click();
  await page.getByRole("region", { name: "Em andamento" }).waitFor();
  const me = await (await page.request.get("/api/me")).json();
  await page.request.post("/api/me/tour-seen", { headers: { "X-CSRF-Token": me.csrf_token } });

  await page.getByRole("link", { name: "Propostas" }).first().click();
  await page.getByText(/Quando ela for aceita, vira um projeto/).waitFor(); // none yet: what a proposal is
  await shoot(page, "11-propostas-vazia");
  await page.setViewportSize(SIZES[0]!);
  await page.getByRole("button", { name: "Nova proposta" }).click();
  const dialog = page.getByRole("dialog", { name: "Nova proposta" });
  await dialog.getByLabel("Nome do projeto").fill("Casa do Lago");
  await dialog.getByLabel("Cliente").fill("Família Souza");
  await shoot(page, "11b-nova-proposta");
  await page.setViewportSize(SIZES[0]!);
  await dialog.getByRole("button", { name: "Criar proposta" }).click();
  // Its services first: the type's stages, its usual ones ticked (2 Nov 2026).
  const services = page.getByRole("dialog", { name: "Serviços da proposta" });
  await services.getByRole("checkbox").first().waitFor();
  await shoot(page, "11b2-servicos-da-proposta");
  await page.setViewportSize(SIZES[0]!);
  await services.getByRole("button", { name: "Continuar" }).click();
  await page.getByLabel(/Valor total/).waitFor();
  await page.getByLabel(/Valor total/).pressSequentially("2900000");
  await page.getByLabel("Número de parcelas").fill("3");
  await page.getByRole("button", { name: "Aplicar" }).click();
  await page.getByText("vinte e nove mil reais").first().waitFor();
  await shoot(page, "11c-escrever-proposta");
  await page.setViewportSize(SIZES[0]!);
  await page.getByRole("button", { name: "Salvar proposta" }).click();
  await page.waitForURL(/\/casa-do-lago$/);
  await page.getByRole("heading", { name: "Casa do Lago" }).first().waitFor();
  await shoot(page, "11d-pagina-da-proposta");
  await page.setViewportSize(SIZES[0]!);
  const bar = page.getByRole("navigation", { name: "Ferramentas do escritório" });
  await bar.getByRole("button", { name: "Proposta aceita" }).click();
  await shoot(page, "11e-aceitar-proposta");
  await page.setViewportSize(SIZES[0]!);
  await page.getByRole("alertdialog").getByRole("button", { name: "Criar projeto" }).click();
  // The project's setup steps, the proposal's services as its stages (2 Nov 2026).
  const setup = page.getByRole("dialog", { name: "Etapas" });
  await setup.getByRole("checkbox").first().waitFor();
  await shoot(page, "11f-etapas-da-proposta");
  await page.setViewportSize(SIZES[0]!);
  await setup.getByRole("button", { name: "Continuar" }).click();
  const details = page.getByRole("dialog", { name: "Descrição e informações" });
  await details.getByLabel("Descrição").fill("Residência de campo com vista para o lago.");
  await shoot(page, "11f2-descricao-do-projeto");
  await page.setViewportSize(SIZES[0]!);
  await details.getByRole("button", { name: "Fechar" }).click();
  await page.getByRole("region", { name: "Proposta" }).waitFor();
  await shoot(page, "11g-projeto-com-proposta");
  await page.setViewportSize(SIZES[0]!);
  await page.goto("/painel/propostas");
  await page.getByRole("region", { name: /Aceitas/ }).waitFor();
  await shoot(page, "11h-propostas");
});
