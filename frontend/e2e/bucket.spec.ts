// An office whose files are in Unio's own storage (A50), end to end: the real app
// signed in to the database as in production, its local stand-in for the bucket,
// and a real browser. "Estúdio Norte" is switched for this; the other tests use Alinea.
import { execFileSync } from "node:child_process";
import { mkdirSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import { E2E_ENV, PORT } from "../playwright.config";

const NORTE = `http://norte.localhost:${PORT}`;

function command(...args: string[]): string {
  return execFileSync("uv", ["run", "python", "-m", ...args], {
    cwd: "..",
    env: { ...process.env, ...E2E_ENV },
    encoding: "utf-8",
  });
}

const SWITCH = `
import sys, psycopg
with psycopg.connect(sys.argv[1]) as db:
    db.execute("UPDATE tenants SET file_store = 'bucket' WHERE slug = 'norte'")
`;

/** With SCREENSHOTS_DIR set, for the pull request; else nothing. */
async function shoot(page: Page, name: string) {
  const out = process.env.SCREENSHOTS_DIR;
  if (!out) return;
  mkdirSync(out, { recursive: true });
  const was = page.viewportSize()!;
  for (const [size, width, height] of [["desktop", 1280, 860], ["phone", 390, 844]] as const) {
    await page.setViewportSize({ width, height });
    await page.screenshot({ path: `${out}/${name}-${size}.png`, animations: "disabled" });
  }
  await page.setViewportSize(was);
}

test("files in Unio's storage: sent, seen, versioned, hidden, archived, restored", async ({ page, browser }) => {
  page.on("console", (message) => {
    if (/Content Security Policy/i.test(message.text())) throw new Error(message.text());
  });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const link = command(
    "backend.commands.staff", "add", "--tenant", "norte", "--email", "teste@norte.example",
    "--name", "Teste", "--role", "owner",
  ).match(/http\S+#token=\S+/)![0].replace(/:\d+\//, `:${PORT}/`);
  execFileSync(
    "uv",
    ["run", "python", "-c", SWITCH, E2E_ENV.MIGRATION_DATABASE_URL.replace("+psycopg", "")],
    { cwd: "..", env: { ...process.env, ...E2E_ENV } },
  );

  await page.goto(link);
  await page.getByLabel("Nova senha").fill("senha-escolhida");
  await page.getByLabel("Repita a senha").fill("senha-escolhida");
  await page.getByRole("button", { name: "Salvar senha e entrar" }).click();
  await page.getByRole("heading", { name: "Projetos" }).waitFor();
  const me = await (await page.request.get(`${NORTE}/api/me`)).json();
  await page.request.post(`${NORTE}/api/me/tour-seen`, { headers: { "X-CSRF-Token": me.csrf_token } });

  await page.goto(`${NORTE}/casa-jardim`);
  // A photo drawn here, so its small image is a real one.
  const photo = Buffer.from(
    (
      await page.evaluate(() => {
        const canvas = Object.assign(document.createElement("canvas"), { width: 1600, height: 1000 });
        const ink = canvas.getContext("2d")!;
        ink.fillStyle = "#c9d3c0";
        ink.fillRect(0, 0, 1600, 1000);
        ink.fillStyle = "#43543b";
        ink.fillRect(300, 420, 1000, 380);
        return canvas.toDataURL("image/jpeg").split(",")[1]!;
      })
    ),
    "base64",
  );
  await page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name: "Editar" }).click();
  await page.getByRole("list", { name: "Etapas" }).getByRole("button").first().click();
  const stage = page.locator("#stage-0");
  const send = (name: string) =>
    stage.getByLabel("Enviar arquivos para a etapa").setInputFiles({ name, mimeType: "image/jpeg", buffer: photo });

  await send("Fachada.jpg");
  await expect(stage.getByRole("button", { name: "Abrir Fachada.jpg" })).toBeVisible();
  // Its small image, made just now, and not the photo itself.
  const picture = stage.locator('[data-file] img').first();
  await expect.poll(() => picture.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(480);

  await send("Fachada.jpg");
  await page.getByRole("button", { name: "Sim, enviar como v2" }).click();
  await expect(stage.getByRole("button", { name: "2 versões" })).toBeVisible();

  const act = async (item: RegExp) => {
    await stage.getByRole("button", { name: "Ações para Fachada.jpg" }).click();
    await page.getByRole("menuitem", { name: item }).click();
  };
  await stage.getByRole("button", { name: "Ações para Fachada.jpg" }).click();
  await shoot(page, "a50-menu-do-arquivo");
  await page.getByRole("menuitem", { name: /Ocultar do cliente/ }).click();
  await expect(stage.getByText("Oculto do cliente")).toBeVisible();
  await expect(page.getByRole("menuitem")).toHaveCount(0);
  await shoot(page, "a50-arquivo-oculto");

  const visitor = await (await browser.newContext()).newPage();
  const seen = async () => {
    const listed = await visitor.request.get(`${NORTE}/api/pages/casa-jardim/files`);
    return ((await listed.json()).stages as { groups: { files: { name: string }[] }[] }[]).flatMap((s) =>
      s.groups.flatMap((g) => g.files.map((f) => f.name)),
    );
  };
  expect(await seen()).toEqual([]);
  const mode = (name: string) =>
    page.getByRole("navigation", { name: "Ferramentas do escritório" }).getByRole("button", { name }).click();
  await mode("Ver como cliente");
  await expect(stage.getByRole("button", { name: "Abrir Fachada.jpg" })).toHaveCount(0);
  await mode("Editar");
  await act(/Mostrar ao cliente/);
  await expect(stage.getByText("Oculto do cliente")).toHaveCount(0);
  expect(await seen()).toEqual(["Fachada.jpg"]);

  await act(/^Arquivar/);
  await expect(stage.getByRole("button", { name: "Abrir Fachada.jpg" })).toHaveCount(0);
  await page.getByRole("button", { name: "Arquivos arquivados" }).click();
  const archived = page.getByRole("dialog", { name: "Arquivos arquivados" });
  await expect(archived.getByText("Fachada.jpg", { exact: true })).toBeVisible();
  await shoot(page, "a50-arquivos-arquivados");
  await archived.getByRole("button", { name: "Restaurar Fachada.jpg" }).click();
  await expect(archived.getByText("Nenhum arquivo arquivado.")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(stage.getByRole("button", { name: "2 versões" })).toBeVisible();
  expect(await seen()).toEqual(["Fachada.jpg"]);
});
