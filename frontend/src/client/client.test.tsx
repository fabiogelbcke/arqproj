import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";

import type { Schemas } from "../api/client";
import { fakeApi, TENANT } from "../test/render";
import * as imageCrop from "../ui/imageCrop";
import { ClientApp, slugFromPath } from "./ClientApp";
import { detailValue, googleCalendarLink, meetingWhen, paragraphs, type Page } from "./format";
import { entriesFor } from "./Updates";
import { shownFiles, sortFiles } from "./FileTools";
import { cardIds } from "./ProjectPage";
import { loadPhoneFormatting } from "../ui/phone";

// The guided tour (Driver.js) is checked in the browser tests; here, when it starts.
const tour = vi.hoisted(() => ({ startTour: vi.fn() }));
vi.mock("./Tour", () => tour);

// The browser's image decoding and canvas aren't in the test DOM: an image of 1200×800.
vi.mock("../ui/imageCrop", async (original) => ({
  ...(await original<typeof import("../ui/imageCrop")>()),
  loadImage: vi.fn(async () => ({ naturalWidth: 1200, naturalHeight: 800 }) as HTMLImageElement),
  withoutBackground: vi.fn(async () => null),
  cropToFile: vi.fn(async (_image: unknown, _box: unknown, output: { type: string }, name: string) => new File(["x"], name, { type: output.type })),
}));

const PAGE: Page = {
  id: "6f1c1d1e-0000-4000-8000-0000000000b1",
  office: { name: "Alinea", logo_url: null, logo_dark_url: null },
  team: [],
  locale: "pt-BR",
  timezone: "America/Sao_Paulo",
  name: "Casa Jardim",
  client_name: "Família Oliveira",
  project_type: "Projeto Arquitetônico",
  project_type_key: "architecture",
  description: "Residência no alto.\n- Concreto aparente\n- Brises de madeira",
  cover_url: null,
  features: [],
  completed: false,
  archived: false,
  last_update: "2026-10-15T23:30:00Z", // 20:30 in São Paulo: still the 15th there
  details: [
    { key: "site_area", label: "Área do terreno", type: "area", value: 1240 },
    { key: "start_date", label: "Início", type: "date", value: "2026-03-02" },
  ],
  stages: [
    { position: 1, title: "Briefing", about: "Necessidades e orçamento.", notes: "", completed: true },
    { position: 2, title: "Levantamento", about: "Análise do terreno.", notes: "Medidas conferidas.", completed: false },
    { position: 3, title: "Estudo Preliminar", about: null, notes: "", completed: false },
  ],
  next_meeting: {
    title: "Apresentação",
    starts_at: "2026-10-21T19:00:00Z",
    ends_at: "2026-10-21T20:00:00Z",
    location: "Online",
    link: "https://meet.example/abc",
  },
  in_proposal: false,
  proposal: null,
  proposal_url: null,
  whatsapp: false,
};

function at(path: string, handlers: Record<string, () => { status?: number; body?: unknown }>) {
  window.history.pushState({}, "", path);
  fakeApi({ "GET /api/tenant": () => ({ body: TENANT }), ...handlers });
  render(<ClientApp />);
}

afterEach(() => vi.unstubAllGlobals());

function phoneViewport() {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(max-width: 760px)",
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

describe("the client page", () => {
  it.each(["", PAGE.description])("shows a mobile description only when supplied: %j", async (description) => {
    phoneViewport();
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, description } }) });
    await userEvent.click(await screen.findByText("Detalhes do projeto"));
    const summary = screen.getByText("Detalhes do projeto").closest("details")!;
    expect(summary).toHaveAttribute("open");
    expect(within(summary).getByText(PAGE.client_name.toUpperCase())).toBeVisible();
    if (description) {
      expect(within(summary).getByText("Residência no alto.")).toBeVisible();
    } else {
      expect(within(summary).queryByText("Descrição do projeto")).toBeNull();
    }
  });
  it("shows the project with the current stage open", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    // The name as typed (the stylesheet sets it in capitals).
    expect(await screen.findByRole("heading", { level: 1, name: "Casa Jardim" })).toHaveTextContent(/^Casa Jardim$/);
    expect(screen.getByText("Medidas conferidas.")).toBeVisible(); // stage 2 is current
    expect(screen.getByText("1.240 m²")).toBeInTheDocument();
    expect(screen.getByText("15/10/2026")).toBeInTheDocument(); // the office's day
    expect(screen.queryByText(/^Responsáve/)).toBeNull(); // no members: no row
    await waitFor(() => expect(document.title).toBe("Casa Jardim · Alinea")); // set after drawing
  });

  it("names the project's members as its responsible (A41)", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, team: ["Ana Souza", "Pedro Lima"] } }) });
    const label = (await screen.findAllByText("Responsáveis"))[0]!;
    expect(label.closest("div")).toHaveTextContent("Ana Souza e Pedro Lima");
  });

  it("says Responsável for one member, and nothing without members", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, team: ["Pedro Lima"] } }) });
    expect((await screen.findAllByText("Responsável"))[0]!.closest("div")).toHaveTextContent("Pedro Lima");
  });

  it("saves the theme where the painel reads it, from the header's own switch", async () => {
    localStorage.clear();
    document.documentElement.dataset.theme = "light";
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    // A client, not signed in: "Modo escuro" on its own, no ☰ menu for one choice.
    const dark = await screen.findByRole("switch", { name: "Modo escuro" });
    expect(screen.queryByRole("button", { name: "Menu" })).toBeNull();
    expect(dark).not.toBeChecked();
    await userEvent.click(dark);
    expect(dark).toBeChecked();
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("theme")).toBe("dark"); // the painel's key too (app.test)
    await userEvent.click(dark);
    expect(localStorage.getItem("theme")).toBe("light");
  });

  it("signs a client up for the updates by email", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "POST /api/pages/casa-jardim/subscribe": () => ({ status: 204 }),
    });
    render(<ClientApp />);
    const box = await screen.findByRole("region", { name: "Receber atualizações" });
    const field = within(box).getByLabelText("Seu e-mail");
    await userEvent.type(field, "ana@gmail");
    await userEvent.click(within(box).getByRole("button", { name: "Inscrever-se" }));
    expect(within(box).getByRole("alert")).toHaveTextContent("Informe um e-mail válido");
    expect(sent.some((r) => r.path.endsWith("/subscribe"))).toBe(false);
    await userEvent.type(field, ".con");
    await userEvent.click(within(box).getByRole("button", { name: "ana@gmail.com" })); // the typo's fix
    await userEvent.click(within(box).getByRole("button", { name: "Inscrever-se" }));
    expect(await within(box).findByRole("status")).toHaveTextContent("ana@gmail.com foi cadastrado para receber atualizações deste projeto.");
    expect(sent.find((r) => r.path.endsWith("/subscribe"))?.body).toEqual({ email: "ana@gmail.com" });
  });

  it("signs a client up for the updates by WhatsApp, where the office has them (A47)", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, whatsapp: true } }),
      "POST /api/pages/casa-jardim/whatsapp": () => ({ status: 204 }),
    });
    render(<ClientApp />);
    const box = await screen.findByRole("region", { name: "Receber atualizações" });
    // One box, WhatsApp first: it's what clients use most.
    expect(within(box).getByRole("radio", { name: "WhatsApp" })).toBeChecked();
    // Each card that may change columns has its own place in the order: two with
    // the same one swapped on every render, and the page never settled (balance.ts).
    const order = [...document.querySelectorAll("[data-movable]")].map((card) => card.getAttribute("data-movable"));
    expect(order.length).toBeGreaterThanOrEqual(2);
    expect(new Set(order).size).toBe(order.length);
    // What they agree to: messages by WhatsApp about their project.
    expect(within(box).getByText(/atualizações sobre seu projeto pelo WhatsApp/)).toBeInTheDocument();
    const field = within(box).getByLabelText("Seu WhatsApp");
    await userEvent.type(field, "(11) 3456-7890"); // a landline
    await userEvent.click(within(box).getByRole("button", { name: "Inscrever-se" }));
    expect(within(box).getByRole("alert")).toHaveTextContent("Informe um celular com DDD");
    expect(sent.some((r) => r.path.endsWith("/whatsapp"))).toBe(false);
    await userEvent.clear(field);
    await userEvent.type(field, "(11) 98765-4321");
    await userEvent.click(within(box).getByRole("button", { name: "Inscrever-se" }));
    expect(await within(box).findByRole("status")).toHaveTextContent("Enviamos uma mensagem para (11) 98765-4321.");
    expect(sent.find((r) => r.path.endsWith("/whatsapp"))?.body).toEqual({ phone: "+5511987654321" });
  });

  it("on a phone, folds the sign-up box until its title is tapped, every visit", async () => {
    phoneViewport();
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, whatsapp: true } }) });
    const box = await screen.findByRole("region", { name: "Receber atualizações" });
    const title = within(box).getByRole("button", { name: "Receber atualizações" });
    expect(title).toHaveAttribute("aria-expanded", "false");
    expect(within(box).getByLabelText("Seu WhatsApp")).not.toBeVisible();
    await userEvent.click(title);
    expect(title).toHaveAttribute("aria-expanded", "true");
    expect(within(box).getByRole("radio", { name: "WhatsApp" })).toBeVisible();
    expect(within(box).getByLabelText("Seu WhatsApp")).toBeVisible();
    await userEvent.click(title);
    expect(within(box).getByLabelText("Seu WhatsApp")).not.toBeVisible();
  });

  it("shapes a number as it is typed, a Brazilian one and another country's", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, whatsapp: true } }) });
    const box = await screen.findByRole("region", { name: "Receber atualizações" });
    const field = within(box).getByLabelText("Seu WhatsApp");
    await loadPhoneFormatting(); // fetched on the field's first focus
    await userEvent.type(field, "11987654321");
    expect(field).toHaveValue("(11) 98765-4321");
    await userEvent.type(field, "{Backspace}{Backspace}{Backspace}{Backspace}{Backspace}");
    expect(field).toHaveValue("(11) 98765"); // the dash stays deleted
    await userEvent.clear(field);
    await userEvent.type(field, "+16506445790");
    expect(field).toHaveValue("+1 650 644 5790");
  });

  it("on a larger screen, the sign-up box is simply open", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, whatsapp: true } }) });
    const box = await screen.findByRole("region", { name: "Receber atualizações" });
    expect(within(box).queryByRole("button", { name: "Receber atualizações" })).toBeNull();
    expect(within(box).getByLabelText("Seu WhatsApp")).toBeVisible();
  });

  it("offers no WhatsApp sign-up where the office doesn't have it", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    const box = await screen.findByRole("region", { name: "Receber atualizações" });
    expect(within(box).queryByRole("radio")).toBeNull(); // nothing to choose
    expect(within(box).queryByLabelText("Seu WhatsApp")).toBeNull();
    expect(within(box).getByLabelText("Seu e-mail")).toBeVisible();
  });

  it("switches between WhatsApp and email in one box, keeping what was typed", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, whatsapp: true } }),
      "POST /api/pages/casa-jardim/whatsapp": () => ({ status: 204 }),
      "POST /api/pages/casa-jardim/subscribe": () => ({ status: 204 }),
    });
    render(<ClientApp />);
    const box = await screen.findByRole("region", { name: "Receber atualizações" });
    expect(within(box).getByLabelText("Seu e-mail")).not.toBeVisible(); // hidden until chosen
    await userEvent.type(within(box).getByLabelText("Seu WhatsApp"), "(11) 98765");
    await userEvent.click(within(box).getByRole("radio", { name: "E-mail" }));
    expect(within(box).getByLabelText("Seu WhatsApp")).not.toBeVisible();
    await userEvent.type(within(box).getByLabelText("Seu e-mail"), "ana@gmail.com");
    await userEvent.click(within(box).getByRole("button", { name: "Inscrever-se" }));
    expect(await within(box).findByRole("status")).toHaveTextContent("ana@gmail.com foi cadastrado");
    // Back to WhatsApp: the number is still there, and it signs up too.
    await userEvent.click(within(box).getByRole("radio", { name: "WhatsApp" }));
    const phone = within(box).getByLabelText("Seu WhatsApp");
    expect(phone).toHaveValue("(11) 98765");
    await userEvent.type(phone, "-4321");
    await userEvent.click(within(box).getByRole("button", { name: "Inscrever-se" }));
    expect(await within(box).findByRole("status")).toHaveTextContent("Enviamos uma mensagem para (11) 98765-4321.");
    expect(sent.filter((r) => r.path.endsWith("/subscribe") || r.path.endsWith("/whatsapp"))).toHaveLength(2);
  });

  it("names the address it sent, even if the box changed meanwhile", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    fakeApi({ "GET /api/tenant": () => ({ body: TENANT }), "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    // The sign-up answers only when the test says so.
    const others = globalThis.fetch;
    let answer: (value: Response) => void = () => {};
    vi.stubGlobal(
      "fetch",
      vi.fn((given: Request) =>
        new URL(given.url).pathname.endsWith("/subscribe")
          ? new Promise<Response>((resolve) => (answer = resolve))
          : others(given),
      ),
    );
    render(<ClientApp />);
    const box = await screen.findByRole("region", { name: "Receber atualizações" });
    const field = within(box).getByLabelText("Seu e-mail");
    await userEvent.type(field, "ana@gmail.com");
    await userEvent.click(within(box).getByRole("button", { name: "Inscrever-se" }));
    await userEvent.type(field, "x"); // while it's on its way
    answer(new Response(null, { status: 204 }));
    expect(await within(box).findByRole("status")).toHaveTextContent("ana@gmail.com foi cadastrado para receber");
  });

  it.each(["completed", "archived"] as const)("offers no email updates on a project %s", async (state) => {
    // An archived one would refuse every sign-up.
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, [state]: true } }) });
    expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Receber atualizações" })).toBeNull();
  });

  it("says when a project archived since the page loaded sends no more updates", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "POST /api/pages/casa-jardim/subscribe": () => ({ status: 409, body: { error: "project_archived" } }),
    });
    const box = await screen.findByRole("region", { name: "Receber atualizações" });
    await userEvent.type(within(box).getByLabelText("Seu e-mail"), "ana@gmail.com");
    await userEvent.click(within(box).getByRole("button", { name: "Inscrever-se" }));
    expect(await within(box).findByRole("alert")).toHaveTextContent("Este projeto não envia mais atualizações.");
  });

  it("starts each stage's name with a capital in the stages at the top, as typed elsewhere", async () => {
    const stages = PAGE.stages.map((stage, i) => (i === 1 ? { ...stage, title: "visita técnica" } : stage));
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, stages } }) });
    const top = await screen.findByRole("list", { name: "Etapas" });
    expect(within(top).getByRole("button", { name: /^Visita técnica/ })).toBeInTheDocument();
    // The stage's own heading keeps the name as typed; the page shows it in capitals.
    expect(screen.getByRole("heading", { name: "visita técnica" })).toBeInTheDocument();
  });

  it("explains a stage in the project type's words", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    await userEvent.click(await screen.findByRole("button", { name: "Sobre esta etapa: Briefing" }));
    expect(screen.getByText("Necessidades e orçamento.")).toBeVisible();
    // A stage without a description has no "Sobre esta etapa".
    expect(screen.queryByRole("button", { name: "Sobre esta etapa: Estudo Preliminar" })).toBeNull();
  });

  // Two open at once overlapped, the later stage's over the earlier one's.
  it("keeps one stage's \"Sobre esta etapa\" open at a time", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    await userEvent.click(await screen.findByRole("button", { name: "Sobre esta etapa: Levantamento" }));
    expect(screen.getByText("Análise do terreno.")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Sobre esta etapa: Briefing" }));
    expect(screen.getByText("Necessidades e orçamento.")).toBeVisible();
    expect(screen.getByText("Análise do terreno.")).not.toBeVisible();
  });

  it("closes \"Sobre esta etapa\" with a click elsewhere on the page, or Esc", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    await userEvent.click(await screen.findByRole("button", { name: "Sobre esta etapa: Briefing" }));
    await userEvent.click(screen.getByText("Necessidades e orçamento.")); // its own text: stays
    expect(screen.getByText("Necessidades e orçamento.")).toBeVisible();
    await userEvent.click(document.body);
    expect(screen.getByText("Necessidades e orçamento.")).not.toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Sobre esta etapa: Briefing" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.getByText("Necessidades e orçamento.")).not.toBeVisible();
  });

  it("lists the stages as a checklist under a bar of how many are completed", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, stages: PAGE.stages.map((stage, i) => ({ ...stage, completed: i !== 1 })) },
      }),
    });
    const timeline = await screen.findByRole("list", { name: "Etapas" });
    // Completed in any order: the first and the third, not the second.
    const items = within(timeline).getAllByRole("listitem");
    expect(items.map((item) => item.className.includes("is-done"))).toEqual([true, false, true]);
    expect(within(items[0]!).getByText("Concluída")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "2 de 3 etapas concluídas" });
    expect(bar).toHaveAttribute("aria-valuenow", "2");
    // The stage open at first is the first one still open.
    expect(document.querySelector(".stage.is-expanded h2")?.textContent).toBe("Levantamento");
  });

  it("on a phone, shows how many stages are completed over the stages (no checklist there)", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query.includes("max-width"),
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    expect(await screen.findByRole("progressbar", { name: "1 de 3 etapas concluídas" })).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Etapas" })).toBeNull();
    // A closed completed stage says so with a check beside its name.
    expect(within(document.getElementById("stage-0")!).getByRole("img", { name: "Etapa concluída" })).toBeInTheDocument();
  });

  it("opens a stage from the timeline", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    const timeline = await screen.findByRole("list", { name: "Etapas" });
    Element.prototype.scrollIntoView = vi.fn();
    await userEvent.click(within(timeline).getByRole("button", { name: /Estudo Preliminar/ }));
    const section = document.getElementById("stage-2")!;
    expect(section.className).toContain("is-expanded");
    // The stage open at first closes: one stage open at a time.
    expect(document.getElementById("stage-1")!.className).not.toContain("is-expanded");
  });

  it("opens and closes a stage on a click anywhere on its head, one at a time", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    const expanded = () => [...document.querySelectorAll(".stage.is-expanded")].map((stage) => stage.id);
    await screen.findByRole("heading", { level: 2, name: "Briefing" });
    expect(expanded()).toEqual(["stage-1"]); // the current one
    // Opening another closes the one that was open.
    await userEvent.click(screen.getByRole("heading", { level: 2, name: "Briefing" }));
    expect(expanded()).toEqual(["stage-0"]);
    expect(screen.getByRole("button", { name: /Briefing/, expanded: true })).toBeInTheDocument(); // the arrow says so too
    await userEvent.click(document.querySelector("#stage-2 .stage__n")!);
    expect(expanded()).toEqual(["stage-2"]);
    // Its own head again closes it: none open.
    await userEvent.click(document.querySelector("#stage-2 .stage__meta")!);
    expect(expanded()).toEqual([]);
    // Its own controls keep their job: "Sobre esta etapa" opens, the stage stays as it was.
    await userEvent.click(screen.getByRole("button", { name: "Sobre esta etapa: Briefing" }));
    expect(screen.getByText("Necessidades e orçamento.")).toBeVisible();
    expect(expanded()).toEqual([]);
    // A click in an open stage's body (its notes, its files) doesn't close it.
    await userEvent.click(screen.getByRole("heading", { level: 2, name: "Levantamento" }));
    await userEvent.click(screen.getByText("Medidas conferidas."));
    expect(expanded()).toContain("stage-1");
  });

  it("on a phone, has no \"Sobre esta etapa\" beside a stage's arrow (for now)", async () => {
    phoneViewport();
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    await screen.findByRole("heading", { level: 1, name: "Casa Jardim" });
    expect(screen.queryByRole("button", { name: /^Sobre esta etapa/ })).toBeNull();
    expect(screen.getAllByRole("button", { name: /^Abrir etapa/ }).length).toBeGreaterThan(0);
  });

  it("numbers every stage the same way on a phone, finished ones too (redesign)", async () => {
    phoneViewport();
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) }); // stage 2 is current
    await screen.findByRole("heading", { level: 1, name: "Casa Jardim" });
    const number = (index: number) => document.querySelector(`#stage-${index} .stage__n`)!;
    expect(number(0)).toHaveTextContent(/^01$/);
    expect(number(1)).toHaveTextContent(/^02$/);
  });

  it("shows the project's type under its title, not among the details", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    await screen.findByRole("heading", { level: 1, name: "Casa Jardim" });
    const kind = document.querySelector(".project-kind");
    expect(kind).toHaveTextContent(PAGE.project_type);
    expect(screen.queryByText("Tipo de projeto")).toBeNull();
  });

  it("leaves out an empty description, so nothing sits blank", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, description: "" } }) });
    await screen.findByRole("heading", { level: 1, name: "Casa Jardim" });
    expect(document.querySelector(".project-layout__desc")).toBeNull();
  });

  it("says when a page doesn't exist, in the office's language", async () => {
    at("/nada", { "GET /api/pages/nada": () => ({ status: 404, body: { error: "page_not_found" } }) });
    expect(await screen.findByRole("heading", { name: "Página não encontrada" })).toBeInTheDocument();
  });

  it("says a disconnected office's page is unavailable, and tells staff how to bring it back", async () => {
    const unavailable = () => ({ status: 503, body: { error: "page_unavailable" } });
    at("/casa-jardim", { "GET /api/pages/casa-jardim": unavailable });
    expect(await screen.findByRole("heading", { name: "Página indisponível" })).toBeInTheDocument();
    expect(screen.getByText(/temporariamente indisponível/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Reconectar" })).toBeNull();
    cleanup();

    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": unavailable,
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
    });
    expect(await screen.findByRole("link", { name: "Reconectar" })).toHaveAttribute("href", "/painel/configuracoes/drive");
    expect(screen.getByText(/Google Drive do escritório está desconectado/)).toBeInTheDocument();
  });

  it("asks for the password on a protected page, then shows it", async () => {
    let unlocked = false;
    let tries = 0;
    window.history.pushState({}, "", "/refugio");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/pages/refugio": () =>
        unlocked ? { body: { ...PAGE, name: "Refúgio" } } : { status: 403, body: { error: "page_locked" } },
      "POST /api/pages/refugio/unlock": (body: unknown) => {
        tries += 1;
        if ((body as { password: string }).password !== "certa") return { status: 401, body: { error: "wrong_page_password" } };
        unlocked = true;
        return { status: 204 };
      },
    });
    render(<ClientApp />);
    expect(await screen.findByRole("heading", { name: "Página protegida" })).toBeInTheDocument();
    expect(screen.queryByText("Refúgio")).toBeNull();
    await userEvent.type(screen.getByLabelText("Senha"), "errada");
    // The client can check what they typed (the shared password field's eye).
    await userEvent.click(screen.getByRole("button", { name: "Mostrar senha" }));
    expect(screen.getByLabelText("Senha")).toHaveAttribute("type", "text");
    await userEvent.click(screen.getByRole("button", { name: "Entrar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Senha incorreta.");
    await userEvent.clear(screen.getByLabelText("Senha"));
    await userEvent.type(screen.getByLabelText("Senha"), "certa");
    await userEvent.click(screen.getByRole("button", { name: "Entrar" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Refúgio" })).toBeInTheDocument();
    expect(tries).toBe(2);
    expect(sent.filter((r) => r.method === "POST").map((r) => r.body)).toEqual([
      { password: "errada" },
      { password: "certa" },
    ]);
  });

  it("tells a device to wait after too many wrong passwords", async () => {
    at("/refugio", {
      "GET /api/pages/refugio": () => ({ status: 403, body: { error: "page_locked" } }),
      "POST /api/pages/refugio/unlock": () => ({ status: 429, body: { error: "too_many_attempts" } }),
    });
    await userEvent.type(await screen.findByLabelText("Senha"), "qualquer");
    await userEvent.click(screen.getByRole("button", { name: "Entrar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Tente novamente em 15 minutos.");
  });

  it("shows any other failure with its support code, never the server's words", async () => {
    at("/casa", {
      "GET /api/pages/casa": () => ({ status: 500, body: { error: "boom", detail: "Traceback…" } }),
    });
    expect(await screen.findByRole("heading", { name: "Não foi possível concluir a ação. Tente novamente em instantes." })).toBeInTheDocument();
    expect(screen.queryByText(/Traceback/)).toBeNull();
  });
});

describe("the files", () => {
  it("shows each stage's files, its subfolders as groups, and how many", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({
        body: {
          stages: [
            { position: 1, groups: [], unavailable: true },
            {
              position: 2,
              groups: [
                { folder: null, files: [{ key: "k1", name: "Planta.pdf", kind: "pdf", size: 2048, modified_at: "2026-10-10T12:00:00Z", older: [] }] },
                { folder: "Fotos", files: [{ key: "k2", name: "Terreno.jpg", kind: "image", size: 10, modified_at: "2026-10-11T12:00:00Z", older: [] }] },
              ],
            },
            { position: 3, groups: [] },
          ],
        },
      }),
    });
    const current = await screen.findByRole("region", { name: "Levantamento" });
    expect(await within(current).findByRole("button", { name: "Abrir Planta.pdf" })).toBeInTheDocument();
    expect(within(current).getByRole("heading", { name: "Fotos" })).toBeInTheDocument();
    expect(within(current).getByText("02 arquivos")).toBeInTheDocument();
    expect(within(current).getByText("2 KB, 10/10/2026")).toBeInTheDocument();
    const first = screen.getByRole("region", { name: "Briefing" });
    expect(within(first).getByText(/Não foi possível carregar os arquivos/)).toBeInTheDocument();
    const third = screen.getByRole("region", { name: "Estudo Preliminar" });
    // Still to come: what to expect, not just "nothing".
    expect(within(third).getByText("Ainda não há arquivos nesta etapa")).toBeInTheDocument();
    expect(within(third).getByText("Assim que o escritório enviar, eles aparecem aqui.")).toBeInTheDocument();
  });

  it("shows an image whose preview fails by its type, never loading the whole file", async () => {
    // On Drive the original is megabytes a card (a fresh upload often has no preview yet).
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({
        body: {
          stages: [
            {
              position: 2,
              groups: [{ folder: null, files: [{ key: "k2", name: "Terreno.jpg", kind: "image", size: 10, modified_at: "2026-10-11T12:00:00Z", older: [] }] }],
            },
          ],
        },
      }),
    });
    const card = (await screen.findByRole("button", { name: "Abrir Terreno.jpg" })).closest(".file") as HTMLElement;
    const preview = card.querySelector("img")!;
    expect(preview).toHaveAttribute("src", "/api/pages/casa-jardim/files/k2/thumb");
    fireEvent.error(preview);
    expect(card.querySelector("img")).toBeNull();
    expect(within(card).getByText("JPG")).toBeInTheDocument();
  });

  it("reads out a card's details with its name", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({
        body: {
          stages: [
            {
              position: 2,
              groups: [{ folder: null, files: [{ key: "k1", name: "Planta.pdf", kind: "pdf", size: 2048, modified_at: "2026-10-10T12:00:00Z", version: 3, updated: true, older: [] }] }],
            },
          ],
        },
      }),
    });
    const open = await screen.findByRole("button", { name: "Abrir Planta.pdf" });
    expect(open).toHaveAccessibleDescription(/v3.*Atualizado.*2 KB, 10\/10\/2026/);
  });

  it("tells staff where to look when the project's folder is gone from Drive, not to try again", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({
        body: {
          stages: [{ position: 1, groups: [], unavailable: true, folder_missing: true }],
          reference: "abc123",
        },
      }),
    });
    const first = await screen.findByRole("region", { name: "Briefing" });
    expect(await within(first).findByText(/A pasta deste projeto não está mais no Drive/)).toBeInTheDocument();
    expect(within(first).getByText(/Código de suporte: abc123/)).toBeInTheDocument();
    expect(within(first).queryByText(/Tente novamente/)).toBeNull();
  });
});

describe("cardIds", () => {
  const file = (name: string, extra: Partial<Schemas["FileOut"]> = {}): Schemas["FileOut"] => ({
    key: Math.random().toString(),
    name,
    kind: "pdf",
    size: 1,
    modified_at: "2026-10-10T12:00:00Z",
    updated: false,
    clash: false,
    hidden: false,
    older: [],
    ...extra,
  });

  it("names a card by what it shows, not by its key, which changes on every listing", () => {
    expect(cardIds([file("Planta.pdf")])).toEqual(cardIds([file("Planta.pdf")]));
  });

  it("tells apart two cards of one name: a clash, or a comparison named like a file", () => {
    const ids = cardIds([file("Planta.pdf"), file("Planta.pdf", { clash: true }), file("Cozinha"), file("Cozinha", { comparison: { after: file("Cozinha (depois).jpg"), before_name: "a", after_name: "b" } })]);
    expect(new Set(ids).size).toBe(4);
  });
});

describe("file versions (A25)", () => {
  const VERSIONED = {
    stages: [
      {
        position: 2,
        groups: [
          {
            folder: null,
            files: [
              {
                key: "k3",
                name: "Planta.pdf",
                kind: "pdf",
                size: 2048,
                modified_at: "2026-10-20T12:00:00Z",
                version: 3,
                updated: true,
                clash: true, // for staff only
                older: [
                  { key: "k2", name: "Planta v2.pdf", kind: "pdf", size: 10, modified_at: "2026-10-12T12:00:00Z", version: 2, older: [] },
                  { key: "k1", name: "Planta.pdf", kind: "pdf", size: 10, modified_at: "2026-10-01T12:00:00Z", version: 1, older: [] },
                ],
              },
            ],
          },
        ],
      },
    ],
  };

  it("shows a document under its clean name with its version, \"Atualizado\" and the older versions to download", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: VERSIONED }),
    });
    const current = await screen.findByRole("region", { name: "Levantamento" });
    const card = (await within(current).findByRole("button", { name: "Abrir Planta.pdf" })).closest(".file")! as HTMLElement;
    expect(within(card).getByLabelText("Versão 3")).toHaveTextContent("v3");
    expect(within(card).getByText("Atualizado")).toBeInTheDocument();
    // Every version in a modal, the current one first, so the card stays one size.
    await userEvent.click(within(card).getByRole("button", { name: "3 versões" }));
    const versions = screen.getByRole("dialog", { name: "Planta.pdf" });
    expect(within(versions).getByText("3 versões")).toBeInTheDocument();
    const rows = within(versions).getAllByRole("listitem");
    expect(rows.map((row) => row.querySelector(".file-versions__number")?.textContent)).toEqual(["v3", "v2", "v1"]);
    expect(within(rows[0]!).getByText("Atual")).toBeInTheDocument();
    expect(rows[2]).toHaveTextContent("01/10/2026 · 10 B");
    expect(within(versions).getByRole("link", { name: "Baixar a versão 2 de Planta.pdf" })).toHaveAttribute(
      "href",
      "/api/pages/casa-jardim/files/k2",
    );
    expect(within(versions).getByRole("link", { name: "Abrir a versão 1 de Planta.pdf" })).toHaveAttribute(
      "href",
      "/api/pages/casa-jardim/files/k1?inline=true",
    );
    await userEvent.click(within(versions).getByRole("button", { name: "Fechar" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    // A clash is for staff to fix; clients aren't told.
    expect(within(card).queryByText(/mesma versão/)).toBeNull();
  });

  it("names a new version in the updates with its number", () => {
    const entries = entriesFor(
      PAGE,
      [{ id: "u1", kind: "file_published", occurred_at: "2026-10-20T12:00:00Z", stage_position: 2, name: "Planta.pdf", version: 3 }],
      (key, values) => (key === "updates.fileVersion" ? `${values!.name}, v${values!.version}` : key),
      "pt-BR",
    );
    expect(entries.map((entry) => entry.title)).toEqual(["Planta.pdf, v3"]);
  });
});

describe("files that can't be listed", () => {
  it("says so in every stage, with the support code, instead of staying blank", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({
        status: 500,
        body: { error: "unexpected" },
        headers: { "X-Request-ID": "ref42" },
      }),
    });
    const current = await screen.findByRole("region", { name: "Levantamento" });
    expect(await within(current).findByText(/Não foi possível carregar os arquivos.*Código de suporte: ref42/)).toBeInTheDocument();
  });
});

describe("the staff bar", () => {
  it("is only there for the office's staff", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    await screen.findByRole("heading", { level: 1, name: "Casa Jardim" });
    expect(screen.queryByRole("navigation", { name: "Ferramentas do escritório" })).toBeNull();
  });

  it("makes the office's logo the way back to the painel, for staff only", async () => {
    at("/casa-jardim", { "GET /api/pages/casa-jardim": () => ({ body: PAGE }) });
    await screen.findByRole("heading", { level: 1, name: "Casa Jardim" });
    expect(screen.queryByRole("link", { name: "Alinea" })).toBeNull();
    cleanup();
    window.history.pushState({}, "", "/casa-jardim");
    fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, staff: { project_id: "p-1", status: "active", row_version: 1 } },
      }),
    });
    render(<ClientApp />);
    expect(await screen.findByRole("link", { name: "Alinea" })).toHaveAttribute("href", "/painel/");
  });

  it.each(["active", "draft"] as const)(
    "says nothing about publishing, even on a draft left over (A35, %s)",
    async (status) => {
      window.history.pushState({}, "", "/casa-jardim");
      fakeApi({
        "GET /api/tenant": () => ({ body: TENANT }),
        "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
        "GET /api/pages/casa-jardim": () => ({
          body: { ...PAGE, staff: { project_id: "p-1", status, row_version: 1 } },
        }),
      });
      render(<ClientApp />);
      const bar = await screen.findByRole("navigation", { name: "Ferramentas do escritório" });
      await within(bar).findByRole("button", { name: "Editar" });
      expect(bar).not.toHaveTextContent(/Publica|Rascunho/);
    },
  );
});

describe("edit mode", () => {
  function asStaff(extra: Record<string, (body: unknown) => { status?: number; body?: unknown }> = {}) {
    let version = 4;
    window.history.pushState({}, "", "/casa-jardim");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, staff: { project_id: "p-1", status: "active", row_version: version } },
      }),
      ...extra,
    });
    render(<ClientApp />);
    return { sent, bump: () => (version += 1) };
  }

  /** Moves a stage in the reorder list by keyboard, as dnd-kit offers it: space on
   *  its handle, the arrows, space. jsdom lays nothing out, so each row gets a box. */
  /** The reorder list's rows, 50 px apart (jsdom lays nothing out). */
  function rowsLaidOut() {
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      const row = this.closest(".stage-order__row");
      const index = row ? [...row.parentElement!.children].indexOf(row) : 0;
      return DOMRect.fromRect({ x: 0, y: index * 50, width: 400, height: 44 });
    });
    onTestFinished(() => void vi.restoreAllMocks());
  }
  async function dragStage(list: HTMLElement, title: string, steps: number) {
    rowsLaidOut();
    const handle = within(list).getByRole("button", { name: `Arrastar ${title}` });
    handle.focus();
    await userEvent.keyboard(" ");
    for (let i = 0; i < Math.abs(steps); i++) await userEvent.keyboard(steps > 0 ? "{ArrowDown}" : "{ArrowUp}");
    await userEvent.keyboard(" ");
  }

  /** A page whose second stage's title and row version come from `state`, as saved. */
  function fakeApiStages(
    state: () => { title: string; version: number },
    extra: Record<string, (body: unknown) => { status?: number; body?: unknown }>,
  ) {
    window.history.pushState({}, "", "/casa-jardim");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => {
        const { title, version } = state();
        const stages = PAGE.stages.map((stage, i) => (i === 1 ? { ...stage, title } : stage));
        return { body: { ...PAGE, stages, staff: { project_id: "p-1", status: "active", row_version: version } } };
      },
      ...extra,
    });
    render(<ClientApp />);
    return sent;
  }

  async function startEditing() {
    const bar = await screen.findByRole("navigation", { name: "Ferramentas do escritório" });
    await waitFor(() => expect(within(bar).getByRole("button", { name: "Editar" })).toBeEnabled());
    await userEvent.click(within(bar).getByRole("button", { name: "Editar" }));
  }

  function withRecipients(recipients: { email: string; subscribed: boolean }[], extra = {}) {
    let saved = recipients;
    return asStaff({
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, staff: { project_id: "p-1", status: "active", row_version: 4, recipients: saved } },
      }),
      "PATCH /api/projects/p-1": (body: unknown) => {
        saved = (body as { recipients: string[] }).recipients.map((email) => ({ email, subscribed: true }));
        return { body: {} };
      },
      ...extra,
    });
  }

  it("in edit mode, says first when nobody gets the project's updates, and adds the client's emails there", async () => {
    const { sent } = withRecipients([{ email: "ana@x.com", subscribed: false }]);
    expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
    expect(screen.queryByText(/Este projeto ainda não tem nenhum cliente/)).toBeNull(); // only in edit mode
    await startEditing();
    const notice = screen.getByRole("note");
    expect(notice).toHaveTextContent("Este projeto ainda não tem nenhum cliente cadastrado para receber atualizações.");
    await userEvent.click(within(notice).getByRole("button", { name: "Adicionar e-mails do cliente" }));
    // The unsubscribed address stays, and can't be removed (A32).
    expect(await screen.findByText("Cancelou os e-mails")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Novo e-mail"), "joao@x.com");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Salvo.");
    expect(sent.find((r) => r.method === "PATCH")?.body).toEqual({ row_version: 4, recipients: ["ana@x.com", "joao@x.com"] });
    await waitFor(() => expect(screen.queryByRole("note")).toBeNull()); // someone gets them now
  });

  it("in edit mode, says nothing about emails when the client gets the updates", async () => {
    withRecipients([{ email: "ana@x.com", subscribed: true }]);
    await startEditing();
    expect(screen.queryByText(/Este projeto ainda não tem nenhum cliente/)).toBeNull();
  });

  it("in edit mode, the client's own \"Atualizações por e-mail\" box gives way", async () => {
    withRecipients([{ email: "ana@x.com", subscribed: true }]);
    expect(await screen.findByRole("region", { name: "Receber atualizações" })).toBeInTheDocument();
    await startEditing();
    expect(screen.queryByRole("region", { name: "Receber atualizações" })).toBeNull();
  });

  it("in edit mode, a page without a cover offers one in its place, cropped to 3:2", async () => {
    const { sent } = asStaff({
      "GET /api/pages/casa-jardim/files": () => ({ body: { stages: [], updates: [] } }),
      "PUT /api/projects/p-1/cover": () => ({ body: {} }),
    });
    await screen.findByRole("navigation", { name: "Ferramentas do escritório" });
    expect(screen.queryByRole("button", { name: /Adicionar foto de capa/ })).toBeNull(); // not for clients
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: /Adicionar foto de capa/ }));
    const picker = await screen.findByRole("dialog", { name: "Escolher foto de capa" });
    await userEvent.click(within(picker).getByRole("button", { name: "Enviar do computador" }));
    const input = document.querySelector('.client input[type="file"][hidden]') as HTMLInputElement;
    await userEvent.upload(input, new File(["jpg"], "obra.jpg", { type: "image/jpeg" }));
    const crop = await screen.findByRole("dialog", { name: "Ajustar a capa" });
    await userEvent.click(await within(crop).findByRole("button", { name: "Usar recorte" }));
    expect(await screen.findByText("Capa atualizada.")).toBeInTheDocument();
    expect(sent.some((r) => r.method === "PUT" && r.path === "/api/projects/p-1/cover")).toBe(true);
  });

  it("in edit mode, one of the suggested photos can be the cover", async () => {
    const { sent } = asStaff({
      "GET /api/pages/casa-jardim/files": () => ({ body: { stages: [], updates: [] } }),
      "GET /api/cover-photos": () => ({ body: [{ name: "capa-07", small_url: "/api/cover-photos/capa-07/small" }] }),
      "PUT /api/projects/p-1/cover/stock": () => ({ body: {} }),
    });
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: /Adicionar foto de capa/ }));
    const picker = await screen.findByRole("dialog", { name: "Escolher foto de capa" });
    await userEvent.click(await within(picker).findByRole("button", { name: "Foto 1" }));
    expect(await screen.findByText("Capa atualizada.")).toBeInTheDocument();
    expect(sent.find((r) => r.method === "PUT")).toMatchObject({ path: "/api/projects/p-1/cover/stock", body: { name: "capa-07" } });
  });

  it("in edit mode, a cover can be changed from the page", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, cover_url: "/api/pages/casa-jardim/cover?v=1", staff: { project_id: "p-1", status: "active", row_version: 4 } },
      }),
      "GET /api/pages/casa-jardim/files": () => ({ body: { stages: [], updates: [] } }),
    });
    render(<ClientApp />);
    await startEditing();
    expect(await screen.findByRole("button", { name: "Trocar capa" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Adicionar foto de capa/ })).toBeNull();
  });

  it("opens on a band made from the cover only with the office's cover_band feature (A40)", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    let features: string[] = [];
    fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, cover_url: "/api/pages/casa-jardim/cover?v=1", features } }),
      "GET /api/pages/casa-jardim/files": () => ({ body: { stages: [], updates: [] } }),
    });
    const { unmount } = render(<ClientApp />);
    expect(await screen.findByRole("img", { name: /Capa/ })).toBeInTheDocument();
    expect(document.querySelector(".project-opening__backdrop")).toBeNull();
    unmount();
    features = ["cover_band"];
    render(<ClientApp />);
    expect(await screen.findByRole("img", { name: /Capa/ })).toBeInTheDocument();
    expect(document.querySelector(".project-opening__backdrop img")).toHaveAttribute("src", "/api/pages/casa-jardim/cover?v=1");
  });

  it("in edit mode, a cover can be removed from the page, after asking", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, cover_url: "/api/pages/casa-jardim/cover?v=1", staff: { project_id: "p-1", status: "active", row_version: 4 } },
      }),
      "GET /api/pages/casa-jardim/files": () => ({ body: { stages: [], updates: [] } }),
      "DELETE /api/projects/p-1/cover": () => ({ body: {} }),
    });
    render(<ClientApp />);
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: "Remover capa" }));
    // Asked first: the photo goes to the trash.
    let ask = screen.getByRole("alertdialog", { name: "Remover a capa?" });
    await userEvent.click(within(ask).getByRole("button", { name: "Cancelar" }));
    expect(sent.some((r) => r.method === "DELETE")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Remover capa" }));
    ask = screen.getByRole("alertdialog", { name: "Remover a capa?" });
    await userEvent.click(within(ask).getByRole("button", { name: "Remover capa" }));
    expect(await screen.findByText("Capa removida.")).toBeInTheDocument();
    expect(sent.some((r) => r.method === "DELETE" && r.path === "/api/projects/p-1/cover")).toBe(true);
  });

  it("starts the page tour once for staff who haven't seen it, and \"?\" replays it", async () => {
    tour.startTour.mockClear();
    window.history.pushState({}, "", "/casa-jardim");
    fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9", page_tour_seen: false } }),
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, staff: { project_id: "p-1", status: "active", row_version: 4 } },
      }),
    });
    render(<ClientApp />);
    await waitFor(() => expect(tour.startTour).toHaveBeenCalledTimes(1));
    expect(tour.startTour.mock.calls[0]![0]).toMatchObject({ markSeen: true });
    await userEvent.click(screen.getByRole("button", { name: "Sua conta" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Ajuda" }));
    await waitFor(() => expect(tour.startTour).toHaveBeenCalledTimes(2));
    expect(tour.startTour.mock.calls[1]![0]).toMatchObject({ markSeen: false });
  });

  it("doesn't start the tour for staff who've seen it, nor for clients", async () => {
    tour.startTour.mockClear();
    asStaff(); // its /api/me has no page_tour_seen: false
    await screen.findByRole("navigation", { name: "Ferramentas do escritório" });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(tour.startTour).not.toHaveBeenCalled();
  });

  it("shows no edit controls until staff switch to Editar", async () => {
    asStaff();
    await screen.findByRole("navigation", { name: "Ferramentas do escritório" });
    expect(screen.queryByRole("button", { name: "Editar descrição" })).toBeNull();
    await startEditing();
    expect(screen.getByRole("button", { name: "Editar descrição" })).toBeInTheDocument();
  });

  it("in edit mode, a click on a section's text opens its editor, as its pencil does", async () => {
    asStaff();
    await screen.findByRole("navigation", { name: "Ferramentas do escritório" });
    await userEvent.click(await screen.findByText("Residência no alto."));
    expect(screen.queryByLabelText("Descrição")).toBeNull(); // not for clients
    await startEditing();
    await userEvent.click(screen.getByText("Residência no alto."));
    expect(await screen.findByLabelText("Descrição")).toBeInTheDocument();
    await userEvent.click(document.querySelector("dl.details-list[data-opens] dd")!);
    expect(await screen.findByLabelText("Tipo de projeto")).toBeInTheDocument();
  });

  it("in edit mode, the meeting's own links keep their job instead of opening its editor", async () => {
    asStaff();
    await startEditing();
    await userEvent.click(await screen.findByText("Adicionar à agenda"));
    expect(screen.queryByRole("group", { name: "Início" })).toBeNull();
    await userEvent.click(screen.getByText("Apresentação"));
    expect(await screen.findByRole("group", { name: "Início" })).toBeInTheDocument();
  });

  it("with no meeting, says so; in edit mode, a button schedules one", async () => {
    asStaff({
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, next_meeting: null, staff: { project_id: "p-1", status: "active", row_version: 4 } },
      }),
    });
    expect(await screen.findByText("Nenhuma reunião agendada")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Agendar reunião" })).toBeNull(); // not for clients
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Agendar reunião" }));
    expect(await screen.findByRole("group", { name: "Início" })).toBeInTheDocument();
  });

  it("lets every stage be completed or reopened on its own, in any order", async () => {
    asStaff(); // Briefing completed
    await startEditing();
    expect(document.querySelector(".rail")).toBeNull();
    const stage = (index: number) => document.getElementById(`stage-${index}`)!;
    expect(within(stage(0)).getByRole("button", { name: "Reabrir etapa" })).toBeInTheDocument();
    expect(within(stage(1)).getByRole("button", { name: "Marcar como concluída" })).toBeInTheDocument();
    expect(within(stage(2)).getByRole("button", { name: "Marcar como concluída" })).toBeInTheDocument();
    // "Reordenar etapas" waits beside "Adicionar etapa".
    expect(screen.getByRole("button", { name: "Reordenar etapas" }).closest(".stage-list-actions")).not.toBeNull();
  });

  it("says a finished stage had no files, and gives edit mode's empty stages to the drop area", async () => {
    const empty = { stages: PAGE.stages.map((stage) => ({ position: stage.position, groups: [] })), updates: [] };
    asStaff({ "GET /api/pages/casa-jardim/files": () => ({ body: empty }) }); // Briefing completed
    const done = await screen.findByRole("region", { name: "Briefing" });
    await userEvent.click(within(done).getByRole("button", { name: "Abrir etapa Briefing" }));
    expect(await within(done).findByText("Esta etapa foi concluída sem arquivos.")).toBeInTheDocument();
    await startEditing();
    expect(document.querySelector(".stage-empty")).toBeNull();
  });

  it("adds a stage from one list: a built-in one at once, or a custom one by its name", async () => {
    const { sent } = asStaff({
      "GET /api/project-types": () => ({
        body: { types: [], stages: [{ key: "survey", title: "Levantamento" }, { key: "legal", title: "Projeto Legal" }] },
      }),
      "POST /api/projects/p-1/stages": () => ({ status: 204 }),
    });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "+ Adicionar etapa" }));
    const list = (await screen.findByLabelText("Etapa")) as HTMLSelectElement;
    // Only the stages the project doesn't have, then the custom one; no name field yet.
    await waitFor(() => expect([...list.options].map((o) => o.text)).toEqual(["Escolher…", "Projeto Legal", "Etapa personalizada…"]));
    expect(screen.queryByLabelText("Nome da etapa")).toBeNull();
    expect(screen.queryByRole("button", { name: "Adicionar" })).toBeNull(); // a built-in stage needs no button
    await userEvent.selectOptions(list, "Etapa personalizada…");
    // "Adicionar" joins "Cancelar" at the bottom, and is off until the stage has a name.
    const add = screen.getByRole("button", { name: "Adicionar" });
    expect(add).toBeDisabled();
    expect(add.parentElement).toBe(screen.getByRole("button", { name: "Cancelar" }).parentElement);
    await userEvent.type(screen.getByLabelText("Nome da etapa"), "Visita técnica");
    await userEvent.click(add);
    await waitFor(() =>
      expect(sent.filter((r) => r.method === "POST").map((r) => r.body)).toEqual([{ row_version: 4, title: "Visita técnica" }]),
    );
  });

  it("says so when a stage would take another stage's name", async () => {
    asStaff({
      "GET /api/project-types": () => ({ body: { types: [], stages: [] } }),
      "POST /api/projects/p-1/stages": () => ({ status: 409, body: { error: "stage_name_taken" } }),
    });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "+ Adicionar etapa" }));
    await userEvent.selectOptions(await screen.findByLabelText("Etapa"), "Etapa personalizada…");
    await userEvent.type(screen.getByLabelText("Nome da etapa"), "levantamento{Enter}");
    expect(await screen.findByText("Já existe uma etapa com esse nome neste projeto. Escolha outro nome.")).toBeInTheDocument();
    expect(screen.getByLabelText("Nome da etapa")).toHaveValue("levantamento"); // kept, to change
  });

  it("adds a custom stage on Enter in its name", async () => {
    const { sent } = asStaff({
      "GET /api/project-types": () => ({ body: { types: [], stages: [] } }),
      "POST /api/projects/p-1/stages": () => ({ status: 204 }),
    });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "+ Adicionar etapa" }));
    await userEvent.selectOptions(await screen.findByLabelText("Etapa"), "Etapa personalizada…");
    await userEvent.type(screen.getByLabelText("Nome da etapa"), "Visita técnica{Enter}");
    await waitFor(() =>
      expect(sent.filter((r) => r.method === "POST").map((r) => r.body)).toEqual([{ row_version: 4, title: "Visita técnica" }]),
    );
  });

  it("opens a closed stage on a click anywhere on it, but closes an open one only from its head", async () => {
    asStaff();
    const fourth = () => document.getElementById("stage-2")!;
    await screen.findByRole("heading", { level: 2, name: "Estudo Preliminar" });
    expect(fourth().className).not.toContain("is-expanded");
    await userEvent.click(fourth()); // its panel, not its head
    expect(fourth().className).toContain("is-expanded");
    await userEvent.click(fourth()); // open: a click in its body leaves it open
    expect(fourth().className).toContain("is-expanded");
  });

  it("reopens a completed project by reopening any of its stages, once confirmed", async () => {
    const { sent } = asStaff({
      "GET /api/pages/casa-jardim": () => ({
        body: {
          ...PAGE,
          completed: true,
          stages: PAGE.stages.map((stage) => ({ ...stage, completed: true })),
          staff: { project_id: "p-1", status: "completed", row_version: 4 },
        },
      }),
      "PUT /api/projects/p-1/stages/2/completion": () => ({ status: 204 }),
    });
    await startEditing();
    expect(screen.getAllByRole("button", { name: "Reabrir etapa" })).toHaveLength(3);
    expect(screen.queryByRole("button", { name: "Reabrir projeto" })).toBeNull();
    await userEvent.click(within(document.getElementById("stage-1")!).getByRole("button", { name: "Reabrir etapa" }));
    const ask = screen.getByRole("alertdialog", { name: "Reabrir “Levantamento”?" });
    expect(ask).toHaveTextContent("o projeto deixará de constar como concluído");
    await userEvent.click(within(ask).getByRole("button", { name: "Reabrir etapa" }));
    await waitFor(() =>
      expect(sent.filter((r) => r.method === "PUT").map((r) => [r.path, r.body])).toEqual([
        ["/api/projects/p-1/stages/2/completion", { row_version: 4, completed: false }],
      ]),
    );
  });

  it("reorders the stages on one list and saves the new order at once", async () => {
    const { sent } = asStaff({ "PUT /api/projects/p-1/stages/order": () => ({ status: 204 }) });
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: "Reordenar etapas" }));
    const list = await screen.findByRole("dialog", { name: "Reordenar etapas" });
    expect(within(list).getByRole("button", { name: "Salvar" })).toBeDisabled(); // nothing changed yet
    expect(within(list).getByText("Concluída").closest("li")).toHaveTextContent(PAGE.stages[0]!.title);
    await dragStage(list, PAGE.stages[0]!.title, 1);
    await userEvent.click(within(list).getByRole("button", { name: "Salvar" }));
    expect(await screen.findByText("Ordem das etapas salva.")).toBeInTheDocument();
    const order = PAGE.stages.map((stage) => stage.position);
    [order[0], order[1]] = [order[1]!, order[0]!];
    expect(sent.find((r) => r.method === "PUT")?.body).toEqual({ row_version: 4, order });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Reordenar etapas" })).toBeNull());
  });

  it("explains reordering the way this device works: touch, or mouse and keyboard", async () => {
    asStaff();
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: "Reordenar etapas" }));
    let list = await screen.findByRole("dialog", { name: "Reordenar etapas" });
    expect(within(list).getByText(/^Arraste uma etapa para mudar a ordem\./)).toBeInTheDocument();
    expect(within(list).queryByText(/Toque e segure/)).toBeNull();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Reordenar etapas" })).toBeNull());
    // A touch screen (the test browser has no matchMedia of its own).
    window.matchMedia = ((query: string) => ({ matches: query === "(pointer: coarse)", media: query })) as typeof window.matchMedia;
    await userEvent.click(screen.getByRole("button", { name: "Reordenar etapas" }));
    list = await screen.findByRole("dialog", { name: "Reordenar etapas" });
    expect(within(list).getByText(/Toque e segure uma etapa/)).toBeInTheDocument();
    expect(within(list).queryByText(/^Arraste uma etapa/)).toBeNull();
    delete (window as { matchMedia?: unknown }).matchMedia;
  });

  /** The order of the titles on the reorder list, as shown. */
  const shownOrder = (list: HTMLElement) =>
    [...list.querySelectorAll(".stage-order__title")].map((title) => title.firstChild?.textContent);

  const atRow = (row: number) => ({ clientX: 100, clientY: row * 50 + 20 });

  /** A finger on `target` at row `from`, held still `hold` ms (on the test's own
   *  clock), then moved to row `to` and lifted. */
  async function touchDrag(target: Element, from: number, to: number, hold: number) {
    rowsLaidOut();
    vi.useFakeTimers();
    try {
      fireEvent.touchStart(target, { touches: [atRow(from)] });
      act(() => void vi.advanceTimersByTime(hold));
      for (let row = from; row <= to; row++) fireEvent.touchMove(target, { touches: [atRow(row + 0.5)] });
      fireEvent.touchEnd(target, { changedTouches: [atRow(to)] });
      act(() => void vi.runOnlyPendingTimers());
    } finally {
      vi.useRealTimers();
    }
  }

  /** A mouse or a finger (`pointerType`) pressed on `target` at row `from`, moved
   *  at once to row `to` and let go: no hold. */
  async function pointerDrag(target: Element, from: number, to: number, pointerType: "mouse" | "touch") {
    rowsLaidOut();
    const at = (row: number) => ({ ...atRow(row), pointerType, isPrimary: true, button: 0, buttons: 1 });
    fireEvent.pointerDown(target, at(from));
    for (let row = from; row <= to; row++) fireEvent.pointerMove(document, at(row + 0.5));
    fireEvent.pointerUp(document, at(to));
    // dnd-kit swallows clicks for 50 ms after a drop: past it, so the next test's clicks land.
    await act(() => new Promise((done) => setTimeout(done, 60)));
  }

  async function openReorder() {
    asStaff({});
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: "Reordenar etapas" }));
    return screen.findByRole("dialog", { name: "Reordenar etapas" });
  }
  const swapped = (before: (string | null | undefined)[]) => [before[1], before[0], ...before.slice(2)];

  it("on a phone, a stage moves only after a press-and-hold; a swipe never moves one", async () => {
    const list = await openReorder();
    const before = shownOrder(list);
    const first = within(list).getByText(PAGE.stages[0]!.title);
    await touchDrag(first, 0, 1, 50); // a swipe, as when scrolling the list
    expect(shownOrder(list)).toEqual(before);
    expect(within(list).getByRole("button", { name: "Salvar" })).toBeDisabled();
    await touchDrag(first, 0, 1, 350); // held still first: the row lifts and moves
    expect(shownOrder(list)).toEqual(swapped(before));
    expect(within(list).getByRole("button", { name: "Salvar" })).toBeEnabled();
  });

  it("Esc while moving a stage cancels the move, not the dialog", async () => {
    const list = await openReorder();
    const before = shownOrder(list);
    rowsLaidOut();
    within(list).getByRole("button", { name: `Arrastar ${PAGE.stages[0]!.title}` }).focus();
    await userEvent.keyboard(" ");
    await userEvent.keyboard("{ArrowDown}");
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("dialog", { name: "Reordenar etapas" })).toBeInTheDocument();
    expect(shownOrder(list)).toEqual(before);
  });

  it("with a mouse, a stage drags from anywhere on its row", async () => {
    const list = await openReorder();
    const before = shownOrder(list);
    await pointerDrag(within(list).getByText(PAGE.stages[0]!.title), 0, 1, "mouse");
    expect(shownOrder(list)).toEqual(swapped(before));
  });

  it.each(["mouse", "touch"] as const)("by its handle a stage drags at once, with no hold (%s)", async (pointer) => {
    const list = await openReorder();
    const before = shownOrder(list);
    const handle = within(list).getByRole("button", { name: `Arrastar ${PAGE.stages[0]!.title}` });
    await pointerDrag(handle, 0, 1, pointer);
    expect(shownOrder(list)).toEqual(swapped(before));
  });

  it("keeps the same stage open after reordering moves it", async () => {
    let reordered = false;
    window.history.pushState({}, "", "/casa-jardim");
    fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => {
        const [briefing, levantamento, estudo] = PAGE.stages;
        const stages = reordered ? [levantamento!, briefing!, estudo!] : PAGE.stages;
        return {
          body: {
            ...PAGE,
            stages: stages.map((stage, i) => ({ ...stage, position: i + 1 })),
            staff: { project_id: "p-1", status: "active", row_version: reordered ? 5 : 4 },
          },
        };
      },
      "PUT /api/projects/p-1/stages/order": () => {
        reordered = true;
        return { status: 204 };
      },
    });
    render(<ClientApp />);
    await startEditing();
    const open = () => document.querySelector(".stage.is-expanded h2")?.textContent;
    expect(open()).toBe("Levantamento");
    await userEvent.click(await screen.findByRole("button", { name: "Reordenar etapas" }));
    const list = await screen.findByRole("dialog", { name: "Reordenar etapas" });
    await dragStage(list, "Levantamento", -1);
    await userEvent.click(within(list).getByRole("button", { name: "Salvar" }));
    await screen.findByText("Ordem das etapas salva.");
    await waitFor(() => expect(document.querySelector("#stage-0 h2")?.textContent).toBe("Levantamento"));
    expect(open()).toBe("Levantamento");
  });

  // A page whose stages swap Briefing and Levantamento once the new order is saved.
  const reorderable = () => {
    let reordered = false;
    window.history.pushState({}, "", "/casa-jardim");
    fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => {
        const [briefing, levantamento, estudo] = PAGE.stages;
        const stages = reordered ? [levantamento!, briefing!, estudo!] : PAGE.stages;
        return {
          body: {
            ...PAGE,
            stages: stages.map((stage, i) => ({ ...stage, position: i + 1 })),
            staff: { project_id: "p-1", status: "active", row_version: reordered ? 5 : 4 },
          },
        };
      },
      "PUT /api/projects/p-1/stages/order": () => {
        reordered = true;
        return { status: 204 };
      },
    });
    render(<ClientApp />);
  };
  const moveLevantamentoUp = async () => {
    await userEvent.click(await screen.findByRole("button", { name: "Reordenar etapas" }));
    const list = await screen.findByRole("dialog", { name: "Reordenar etapas" });
    await dragStage(list, "Levantamento", -1);
    await userEvent.click(within(list).getByRole("button", { name: "Salvar" }));
    await screen.findByText("Ordem das etapas salva.");
    await waitFor(() => expect(document.querySelector("#stage-0 h2")?.textContent).toBe("Levantamento"));
  };

  it("closes Editar etapa after a reorder: another stage is on that row now", async () => {
    reorderable();
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: "Editar etapa Levantamento" }));
    expect(await screen.findByLabelText("Nome da etapa")).toHaveValue("Levantamento");
    expect(await screen.findByDisplayValue("Medidas conferidas.")).toBeInTheDocument();
    await moveLevantamentoUp();
    expect(screen.queryByLabelText("Nome da etapa")).toBeNull();
    expect(screen.queryByDisplayValue("Medidas conferidas.")).toBeNull();
  });

  it("keeps every stage closed after reordering when all were closed", async () => {
    reorderable();
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: /Levantamento/, expanded: true }));
    expect(document.querySelector(".stage.is-expanded")).toBeNull();
    await moveLevantamentoUp();
    expect(document.querySelector(".stage.is-expanded")).toBeNull();
  });

  it("closes the reorder list without saving on Cancelar", async () => {
    const { sent } = asStaff();
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: "Reordenar etapas" }));
    const list = await screen.findByRole("dialog", { name: "Reordenar etapas" });
    await dragStage(list, PAGE.stages[0]!.title, 1);
    await userEvent.click(within(list).getByRole("button", { name: "Cancelar" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Reordenar etapas" })).toBeNull());
    expect(sent.some((r) => r.method === "PUT")).toBe(false);
  });

  it("offers staff an empty description to fill in", async () => {
    phoneViewport();
    asStaff({ "GET /api/pages/casa-jardim": () => ({ body: { ...PAGE, description: "", staff: { project_id: "p-1", status: "active", row_version: 4 } } }) });
    await startEditing();
    expect(await screen.findByRole("button", { name: "Editar descrição" })).toBeInTheDocument();
  });

  it("renames the project from its title, with the page's row version", async () => {
    const { sent } = asStaff({ "PATCH /api/projects/p-1": () => ({ body: {} }) });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar nome do projeto" }));
    const field = await screen.findByLabelText("Nome do projeto");
    await userEvent.clear(field);
    await userEvent.type(field, "Casa Jardim II");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await waitFor(() =>
      expect(sent.find((r) => r.method === "PATCH")?.body).toEqual({ row_version: 4, name: "Casa Jardim II" }),
    );
  });

  it("saves the description with the page's row version", async () => {
    const { sent } = asStaff({ "PATCH /api/projects/p-1/content": () => ({ status: 204 }) });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar descrição" }));
    const box = await screen.findByLabelText("Descrição");
    await userEvent.clear(box);
    await userEvent.type(box, "Casa nova.");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    expect(await screen.findByText("Salvo.")).toBeInTheDocument();
    const request = sent.find((r) => r.method === "PATCH");
    expect(request?.body).toEqual({ row_version: 4, description: "Casa nova." });
    expect(request?.headers.get("X-CSRF-Token")).toBe("csrf-9");
  });

  it("Editar etapa opens the stage with its name in place of the title, and saves the new name", async () => {
    const { sent } = asStaff({ "PATCH /api/projects/p-1/stages/1": () => ({ status: 204 }) });
    await startEditing();
    const briefing = document.getElementById("stage-0")!;
    expect(briefing).not.toHaveClass("is-expanded");
    await userEvent.click(within(briefing).getByRole("button", { name: "Editar etapa Briefing" }));
    expect(briefing).toHaveClass("is-expanded", "is-editing");
    const name = within(briefing).getByLabelText("Nome da etapa");
    await userEvent.clear(name);
    await userEvent.type(name, "Conversa inicial");
    await userEvent.click(within(briefing).getByRole("button", { name: "Salvar" }));
    await waitFor(() =>
      expect(sent.find((r) => r.method === "PATCH")?.body).toEqual({ row_version: 4, title: "Conversa inicial" }),
    );
    expect(sent.some((r) => r.path.endsWith("/notes"))).toBe(false); // the notes didn't change
    await waitFor(() => expect(within(briefing).queryByLabelText("Nome da etapa")).toBeNull());
  });

  it("saves a new name and notes together, the notes with the row version the rename left", async () => {
    const { sent } = asStaff({
      "PATCH /api/projects/p-1/stages/2": () => ({ status: 204 }),
      "PUT /api/projects/p-1/stages/2/notes": () => ({ status: 204 }),
    });
    await startEditing();
    const stage = document.getElementById("stage-1")!;
    await userEvent.click(within(stage).getByRole("button", { name: "Editar etapa Levantamento" }));
    await userEvent.type(within(stage).getByLabelText("Nome da etapa"), " II");
    const notes = within(stage).getByLabelText("Recado da etapa");
    await userEvent.clear(notes);
    await userEvent.type(notes, "Medidas revistas.");
    await userEvent.click(within(stage).getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(sent.some((r) => r.path.endsWith("/notes"))).toBe(true));
    expect(sent.find((r) => r.method === "PATCH")?.body).toEqual({ row_version: 4, title: "Levantamento II" });
    expect(sent.find((r) => r.path.endsWith("/notes"))?.body).toEqual({ row_version: 5, notes: "Medidas revistas." });
  });

  it("after a rename saved but the notes failed, reloads the page so a retry saves only the notes", async () => {
    let title = "Levantamento";
    let version = 4;
    let notesTries = 0;
    const sent = fakeApiStages(() => ({ title, version }), {
      "PATCH /api/projects/p-1/stages/2": (body) => {
        title = (body as { title: string }).title;
        version += 1;
        return { status: 204 };
      },
      "PUT /api/projects/p-1/stages/2/notes": () => {
        notesTries += 1;
        if (notesTries === 1) return { status: 503, body: { error: "service_unavailable" } };
        version += 1;
        return { status: 204 };
      },
    });
    await startEditing();
    const stage = document.getElementById("stage-1")!;
    await userEvent.click(within(stage).getByRole("button", { name: "Editar etapa Levantamento" }));
    await userEvent.type(await within(stage).findByLabelText("Nome da etapa"), " II");
    await userEvent.type(within(stage).getByLabelText("Recado da etapa"), " Até sexta.");
    await userEvent.click(within(stage).getByRole("button", { name: "Salvar" }));
    // The rename is in: the page reloads with it and the next row version.
    await waitFor(() => expect(within(stage).getByRole("button", { name: "Salvar" })).toBeEnabled());
    await waitFor(() => expect(stage.querySelector("h2")).toHaveTextContent("Levantamento II"));
    await userEvent.click(within(stage).getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(notesTries).toBe(2));
    expect(sent.filter((r) => r.method === "PATCH")).toHaveLength(1);
    expect(sent.filter((r) => r.path.endsWith("/notes")).at(-1)?.body).toMatchObject({ row_version: 5 });
  });

  it("a note changed only by spaces the server trims saves nothing and locks nothing", async () => {
    const { sent } = asStaff();
    await startEditing();
    const stage = document.getElementById("stage-1")!;
    await userEvent.click(within(stage).getByRole("button", { name: "Editar etapa Levantamento" }));
    await userEvent.type(await within(stage).findByLabelText("Recado da etapa"), "  ");
    await userEvent.click(within(stage).getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(within(stage).queryByLabelText("Nome da etapa")).toBeNull());
    expect(sent.some((r) => r.method !== "GET")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Editar etapa Briefing" }));
    expect(within(document.getElementById("stage-0")!).getByRole("button", { name: "Salvar" })).toBeEnabled();
  });

  it("won't save a stage name of only spaces", async () => {
    asStaff();
    await startEditing();
    const stage = document.getElementById("stage-1")!;
    await userEvent.click(within(stage).getByRole("button", { name: "Editar etapa Levantamento" }));
    const name = await within(stage).findByLabelText("Nome da etapa");
    await userEvent.clear(name);
    await userEvent.type(name, "   ");
    expect(within(stage).getByRole("button", { name: "Salvar" })).toBeDisabled();
  });

  it("Cancelar and Escape leave Editar etapa without saving", async () => {
    const { sent } = asStaff();
    await startEditing();
    const stage = document.getElementById("stage-1")!;
    await userEvent.click(within(stage).getByRole("button", { name: "Editar etapa Levantamento" }));
    await userEvent.type(within(stage).getByLabelText("Nome da etapa"), " II");
    await userEvent.click(within(stage).getByRole("button", { name: "Cancelar" }));
    expect(within(stage).getByRole("heading", { name: "Levantamento" })).toBeInTheDocument();
    await userEvent.click(within(stage).getByRole("button", { name: "Editar etapa Levantamento" }));
    expect(within(stage).getByLabelText("Nome da etapa")).toHaveValue("Levantamento"); // the draft went
    await userEvent.keyboard("{Escape}");
    expect(within(stage).queryByLabelText("Nome da etapa")).toBeNull();
    expect(sent.some((r) => r.method !== "GET")).toBe(false);
  });

  it("Escape in the remove question closes only the question, not Editar etapa", async () => {
    const { sent } = asStaff();
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar etapa Levantamento" }));
    await userEvent.click(await screen.findByRole("button", { name: /^Remover etapa$/ }));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(screen.getByLabelText("Nome da etapa")).toHaveValue("Levantamento");
    expect(sent.some((r) => r.method === "DELETE")).toBe(false);
  });

  it("several stages can be in Editar etapa at once, and the head's click doesn't close one", async () => {
    asStaff();
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar etapa Briefing" }));
    await userEvent.click(screen.getByRole("button", { name: "Editar etapa Estudo Preliminar" }));
    expect(screen.getAllByLabelText("Nome da etapa")).toHaveLength(2);
    await userEvent.click(document.querySelector<HTMLElement>("#stage-0 .stage__n")!);
    expect(document.getElementById("stage-0")).toHaveClass("is-expanded", "is-editing");
  });

  it("the stage's note, or its \"Recado para o cliente\", opens Editar etapa", async () => {
    asStaff();
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar recado" }));
    expect(within(document.getElementById("stage-1")!).getByLabelText("Nome da etapa")).toBeInTheDocument();
  });

  it("leaving edit mode closes every Editar etapa", async () => {
    asStaff();
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar etapa Briefing" }));
    const bar = screen.getByRole("navigation", { name: "Ferramentas do escritório" });
    await userEvent.click(within(bar).getByRole("button", { name: "Ver como cliente" }));
    await userEvent.click(within(bar).getByRole("button", { name: "Editar" }));
    expect(screen.queryByLabelText("Nome da etapa")).toBeNull();
  });

  it.each([
    ["active", true],
    ["draft", false],
  ])("after the last open stage, asks whether to complete an active project (%s)", async (status, asked) => {
    let done = false; // Levantamento, once completed
    window.history.pushState({}, "", "/casa-jardim");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => ({
        body: {
          ...PAGE,
          stages: PAGE.stages.map((stage, i) => ({ ...stage, completed: i !== 1 || done })), // only Levantamento open
          staff: { project_id: "p-1", status, row_version: done ? 5 : 4 },
        },
      }),
      "PUT /api/projects/p-1/stages/2/completion": () => {
        done = true;
        return { status: 204 };
      },
      "PUT /api/projects/p-1/completion": () => ({ status: 204 }),
    });
    render(<ClientApp />);
    await startEditing();
    await userEvent.click(within(document.getElementById("stage-1")!).getByRole("button", { name: "Marcar como concluída" }));
    await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Concluir etapa" }));
    await screen.findByText("Etapa “Levantamento” concluída.");
    if (!asked) {
      await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
      expect(screen.queryByRole("button", { name: "Concluir projeto" })).toBeNull();
      return;
    }
    // A second question: the project is completed (and emailed) only if staff say so.
    const ask = await screen.findByRole("alertdialog", { name: "Concluir o projeto?" });
    await userEvent.click(within(ask).getByRole("button", { name: "Agora não" }));
    expect(sent.filter((r) => r.path === "/api/projects/p-1/completion")).toEqual([]);
    // Later, from "Concluir projeto" beside "Adicionar etapa", asked again.
    await userEvent.click(await screen.findByRole("button", { name: "Concluir projeto" }));
    const again = screen.getByRole("alertdialog", { name: "Concluir o projeto?" });
    await userEvent.click(within(again).getByRole("button", { name: "Concluir projeto" }));
    await waitFor(() =>
      expect(sent.filter((r) => r.path === "/api/projects/p-1/completion").map((r) => r.body)).toEqual([{ row_version: 5 }]),
    );
  });

  it("changes the project type with the details, only when it changed", async () => {
    const { sent } = asStaff({
      "GET /api/detail-types": () => ({ body: [] }),
      "GET /api/project-types": () => ({
        body: {
          types: [
            { key: "architecture", label: "Projeto Arquitetônico" },
            { key: "renovation", label: "Projeto de Reforma" },
          ],
        },
      }),
      "PATCH /api/projects/p-1/content": () => ({ status: 204 }),
    });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar informações" }));
    const type = await screen.findByLabelText("Tipo de projeto");
    await screen.findByRole("option", { name: "Projeto de Reforma" });
    await userEvent.selectOptions(type, "renovation");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Salvo.");
    expect(sent.find((r) => r.method === "PATCH")?.body).toMatchObject({ project_type: "renovation" });
  });

  it("keeps showing the project's own type when it is hidden for new projects (A44)", async () => {
    const { sent } = asStaff({
      "GET /api/detail-types": () => ({ body: [] }),
      // The page's type, Projeto Arquitetônico, is hidden: the list leaves it out.
      "GET /api/project-types": () => ({ body: { types: [{ key: "renovation", label: "Projeto de Reforma" }] } }),
      "PATCH /api/projects/p-1/content": () => ({ status: 204 }),
    });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar informações" }));
    const type = (await screen.findByLabelText("Tipo de projeto")) as HTMLSelectElement;
    await screen.findByRole("option", { name: "Projeto de Reforma" });
    expect(type.selectedOptions[0]?.textContent).toBe("Projeto Arquitetônico");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Salvo.");
    expect(sent.find((r) => r.method === "PATCH")?.body).not.toHaveProperty("project_type");
  });

  it("names an Outro type, renames it alone, and sends no name for a built-in type", async () => {
    const { sent } = asStaff({
      "GET /api/detail-types": () => ({ body: [] }),
      "GET /api/project-types": () => ({
        body: {
          types: [
            { key: "architecture", label: "Projeto Arquitetônico" },
            { key: "other", label: "Outro" },
          ],
        },
      }),
      "PATCH /api/projects/p-1/content": () => ({ status: 204 }),
    });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar informações" }));
    const type = await screen.findByLabelText("Tipo de projeto");
    await screen.findByRole("option", { name: "Outro" });
    expect(screen.queryByLabelText("Qual é o tipo de projeto?")).toBeNull(); // a built-in type
    await userEvent.selectOptions(type, "other");
    await userEvent.type(screen.getByLabelText("Qual é o tipo de projeto?"), "Maquete física");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Salvo.");
    expect(sent.find((r) => r.method === "PATCH")?.body).toMatchObject({
      project_type: "other",
      custom_type: "Maquete física",
    });
  });

  it("an Outro project's editor starts from its name and sends only a new one", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => ({
        body: {
          ...PAGE,
          project_type: "Maquete física",
          project_type_key: "other",
          staff: { project_id: "p-1", status: "active", row_version: 4 },
        },
      }),
      "GET /api/detail-types": () => ({ body: [] }),
      "GET /api/project-types": () => ({ body: { types: [{ key: "other", label: "Outro" }] } }),
      "PATCH /api/projects/p-1/content": () => ({ status: 204 }),
    });
    render(<ClientApp />);
    expect(await screen.findByText("Maquete física")).toBeInTheDocument(); // in place of a label
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar informações" }));
    const name = await screen.findByLabelText("Qual é o tipo de projeto?");
    expect(name).toHaveValue("Maquete física");
    await userEvent.clear(name);
    await userEvent.type(name, "Maquete");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Salvo.");
    const body = sent.find((r) => r.method === "PATCH")?.body as Record<string, unknown>;
    expect(body).toMatchObject({ custom_type: "Maquete" });
    expect(body).not.toHaveProperty("project_type"); // unchanged
  });

  it("adds a detail from a menu, and areas are typed with no steppers", async () => {
    const { sent } = asStaff({
      "GET /api/detail-types": () => ({
        body: [
          { key: "built_area", label: "Área construída", type: "area" },
          { key: "city", label: "Cidade", type: "text" },
        ],
      }),
      "GET /api/project-types": () => ({ body: { types: [] } }),
      "PATCH /api/projects/p-1/content": () => ({ status: 204 }),
    });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar informações" }));
    // A menu, not a select: nothing in it is marked as chosen.
    await userEvent.click(await screen.findByRole("button", { name: "Adicionar detalhes" }));
    const added = await screen.findByRole("menuitem", { name: "Área construída" });
    expect(screen.queryByRole("option")).toBeNull();
    await userEvent.click(added);
    const area = await screen.findByLabelText("Área construída");
    expect(area).toHaveAttribute("inputmode", "decimal");
    expect(area).toHaveClass("no-spin");
    await userEvent.type(area, "148.5");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Salvo.");
    expect(sent.find((r) => r.method === "PATCH")?.body).toMatchObject({
      details: expect.arrayContaining([{ key: "built_area", value: "148.5" }]),
    });
  });

  it("doesn't offer Editar, nor the tour (it edits), on an archived project", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, staff: { project_id: "p-1", status: "archived", row_version: 4 } },
      }),
    });
    render(<ClientApp />);
    const bar = await screen.findByRole("navigation", { name: "Ferramentas do escritório" });
    const editar = within(bar).getByRole("button", { name: "Editar" });
    expect(editar).toBeDisabled();
    expect(editar).toHaveAttribute("title", expect.stringContaining("desarquive"));
    await userEvent.click(screen.getByRole("button", { name: "Sua conta" }));
    await screen.findByRole("menuitem", { name: "Sair" });
    expect(screen.queryByRole("menuitem", { name: "Ajuda" })).toBeNull();
  });

  function stagePage(stages: () => Page["stages"], version: () => number, extra: Parameters<typeof fakeApi>[0] = {}) {
    window.history.pushState({}, "", "/casa-jardim");
    fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => ({
        body: { ...PAGE, stages: stages(), staff: { project_id: "p-1", status: "active", row_version: version() } },
      }),
      ...extra,
    });
    render(<ClientApp />);
  }

  it("removes a stage from Editar etapa, after asking, and closes the edit", async () => {
    let removed = false;
    stagePage(
      () => (removed ? [PAGE.stages[0]!, PAGE.stages[2]!] : PAGE.stages).map((s, i) => ({ ...s, position: i + 1 })),
      () => (removed ? 5 : 4),
      {
        "DELETE /api/projects/p-1/stages/2": () => {
          removed = true;
          return { status: 204 };
        },
      },
    );
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: "Editar etapa Levantamento" }));
    await userEvent.click(screen.getByRole("button", { name: /^Remover etapa$/ }));
    const confirm = screen.getByRole("alertdialog", { name: "Remover etapa Levantamento" });
    await userEvent.click(within(confirm).getByRole("button", { name: "Remover" }));
    // The row now shows Estudo Preliminar, not in Editar etapa: nothing waits one click from removing it.
    await screen.findByRole("button", { name: "Editar etapa Estudo Preliminar" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.queryByLabelText("Nome da etapa")).toBeNull();
  });

  it("keeps stage saves off until the page shows the change", async () => {
    stagePage(
      () => PAGE.stages,
      () => 4, // the reload hasn't brought the new version yet
      { "PATCH /api/projects/p-1/stages/1": () => ({ status: 204 }) },
    );
    await startEditing();
    await userEvent.click(await screen.findByRole("button", { name: "Editar etapa Briefing" }));
    await userEvent.click(screen.getByRole("button", { name: "Editar etapa Levantamento" }));
    const [briefing, levantamento] = [document.getElementById("stage-0")!, document.getElementById("stage-1")!];
    await userEvent.type(within(briefing).getByLabelText("Nome da etapa"), " II");
    await userEvent.click(within(briefing).getByRole("button", { name: "Salvar" }));
    // A second save would carry the old row version and be refused as "changed meanwhile".
    await waitFor(() => expect(within(levantamento).getByRole("button", { name: "Salvar" })).toBeDisabled());
  });

  describe("uploads and hiding (A31)", () => {
    const FILES = {
      stages: [
        { position: 1, groups: [] },
        {
          position: 2,
          groups: [{ folder: null, files: [{ key: "k1", name: "Planta.pdf", kind: "pdf", size: 2048, modified_at: "2026-10-10T12:00:00Z", older: [] }] }],
        },
        { position: 3, groups: [] },
      ],
    };

    // The browser's own PUT to the upload address: XMLHttpRequest, for progress.
    class FakeXhr {
      static sent: { method: string; url: string; body: unknown }[] = [];
      static answer = 200; // Google's answer to every PUT
      // Set: Google's answer waits until the test calls `finish`.
      static hold: ((finish: () => void) => void) | null = null;
      responseText = "";
      upload: { onprogress?: (event: { lengthComputable: boolean; loaded: number; total: number }) => void } = {};
      status = 0;
      onload?: () => void;
      onerror?: () => void;
      private method = "";
      private url = "";
      open(method: string, url: string) {
        this.method = method;
        this.url = url;
      }
      setRequestHeader() {}
      send(body: File) {
        FakeXhr.sent.push({ method: this.method, url: this.url, body });
        this.upload.onprogress?.({ lengthComputable: true, loaded: body.size, total: body.size });
        this.status = FakeXhr.answer;
        this.responseText = this.status >= 400 ? "storageQuotaExceeded" : "";
        const finish = () => this.onload?.();
        if (FakeXhr.hold) FakeXhr.hold(finish);
        else setTimeout(finish);
      }
    }

    function asEditor(extra: Parameters<typeof fakeApi>[0] = {}) {
      FakeXhr.sent = [];
      FakeXhr.answer = 200;
      FakeXhr.hold = null;
      vi.stubGlobal("XMLHttpRequest", FakeXhr);
      return asStaff({
        "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
        "POST /api/projects/p-1/stages/2/uploads/check": () => ({ body: { matches: [] } }),
        ...extra,
      });
    }

    it("sends a chosen file straight to the address the app opened, then lists again", async () => {
      const { sent } = asEditor({
        "POST /api/projects/p-1/stages/2/uploads": () => ({ body: { upload_url: "https://upload.example/s1" } }),
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      const file = new File(["%PDF"], "Corte.pdf", { type: "application/pdf" });
      await userEvent.upload(await within(stage).findByLabelText("Enviar arquivos para a etapa"), file);
      expect(await screen.findByText("Arquivo enviado.")).toBeInTheDocument();
      expect(sent.find((r) => r.method === "POST" && r.path.endsWith("/uploads"))?.body).toEqual({
        row_version: 4,
        name: "Corte.pdf",
        size: 4,
        mime_type: "application/pdf",
      });
      expect(FakeXhr.sent).toEqual([{ method: "PUT", url: "https://upload.example/s1", body: file }]);
      await waitFor(() =>
        expect(sent.filter((r) => r.method === "GET" && r.path === "/api/pages/casa-jardim/files").length).toBe(2),
      );
    });

    it("says a file sent to Unio's own storage is all there, asking again after a break", async () => {
      let asked = 0;
      const { sent } = asEditor({
        "POST /api/projects/p-1/stages/2/uploads": () => ({
          body: { upload_url: "https://upload.example/s1", upload: "u1" },
        }),
        "POST /api/projects/p-1/stages/2/uploads/done": () =>
          (asked += 1) === 1 ? { status: 503, body: { error: "files_unavailable" } } : { status: 204 },
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.upload(
        await within(stage).findByLabelText("Enviar arquivos para a etapa"),
        new File(["%PDF"], "Corte.pdf", { type: "application/pdf" }),
      );
      const said = () => sent.filter((r) => r.path.endsWith("/uploads/done")).map((r) => r.body);
      const listed = () => sent.filter((r) => r.method === "GET" && r.path === "/api/pages/casa-jardim/files").length;
      await waitFor(() => expect(said()).toEqual([{ upload: "u1" }]));
      expect(listed()).toBe(1); // not shown before the server has it
      await waitFor(() => expect(said()).toEqual([{ upload: "u1" }, { upload: "u1" }]), { timeout: 4000 });
      await waitFor(() => expect(listed()).toBe(2));
    });

    it("says when a new version is the same file again, after its upload broke", async () => {
      let opened = 0;
      const { sent } = asEditor({
        "POST /api/projects/p-1/stages/2/uploads/check": () => ({ body: { matches: [MATCH] } }),
        "POST /api/projects/p-1/stages/2/uploads": () => ({
          body: { upload_url: "https://upload.example/s1", upload: `u${(opened += 1)}` },
        }),
        "POST /api/projects/p-1/stages/2/uploads/failed": () => ({ status: 503, body: { error: "upload_failed" } }),
        "POST /api/projects/p-1/stages/2/uploads/done": () => ({ status: 204 }),
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      const file = new File(["%PDF"], MATCH.name, { type: "application/pdf" });
      const opens = () => sent.filter((r) => r.path.endsWith("/uploads")).map((r) => (r.body as { again?: string }).again);
      for (const answer of [400, 200, 200]) {
        FakeXhr.answer = answer;
        const before = opens().length;
        await userEvent.upload(await within(stage).findByLabelText("Enviar arquivos para a etapa"), file);
        await userEvent.click(await screen.findByRole("button", { name: /Sim, enviar/ }));
        await waitFor(() => expect(opens()).toHaveLength(before + 1));
        await waitFor(() => expect(sent.at(-1)!.path).not.toMatch(/uploads$/));
      }
      expect(opens()).toEqual([undefined, "u1", undefined]); // once it is in, nothing to go on with
    });

    it("keeps a card's open list of versions when the page lists again, though its key is new", async () => {
      // Every listing encrypts the keys afresh: a card keyed by one would be made anew.
      let listed = 0;
      const planta = () => ({
        key: `k${++listed}`,
        name: "Planta.pdf",
        kind: "pdf",
        size: 2048,
        modified_at: "2026-10-10T12:00:00Z",
        version: 2,
        older: [{ key: `old${listed}`, name: "Planta.pdf", kind: "pdf", size: 10, modified_at: "2026-10-01T12:00:00Z", older: [] }],
      });
      let finish: (() => void) | undefined;
      asEditor({
        "GET /api/pages/casa-jardim/files": () => ({
          body: { stages: [{ position: 2, groups: [{ folder: null, files: [planta()] }] }] },
        }),
        "POST /api/projects/p-1/stages/2/uploads": () => ({ body: { upload_url: "https://upload.example/s1" } }),
      });
      FakeXhr.hold = (done) => (finish = done); // asEditor starts afresh
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.upload(
        await within(stage).findByLabelText("Enviar arquivos para a etapa"),
        new File(["%PDF"], "Corte.pdf", { type: "application/pdf" }),
      );
      await waitFor(() => expect(finish).toBeDefined());
      // While another file goes up, staff open this one's versions.
      await userEvent.click(within(stage).getByRole("button", { name: "2 versões" }));
      expect(screen.getByRole("dialog", { name: "Planta.pdf" })).toBeInTheDocument();
      act(() => finish!()); // the upload ends: the page lists again
      await waitFor(() => expect(document.querySelector('[data-file="k2"]')).not.toBeNull());
      expect(screen.getByRole("dialog", { name: "Planta.pdf" })).toBeInTheDocument();
    });

    it("checks a large drop's names in batches the server takes, and sends three files at a time", async () => {
      const finishes: (() => void)[] = [];
      const { sent } = asEditor({
        "POST /api/projects/p-1/stages/2/uploads/check": () => ({ body: { matches: [] } }),
        "POST /api/projects/p-1/stages/2/uploads": () => ({ body: { upload_url: "https://upload.example/s1" } }),
      });
      FakeXhr.hold = (finish) => finishes.push(finish);
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      const files = Array.from({ length: 150 }, (_, i) => new File(["%PDF"], `Foto ${i + 1}.pdf`, { type: "application/pdf" }));
      await userEvent.upload(await within(stage).findByLabelText("Enviar arquivos para a etapa"), files);
      await waitFor(() => expect(FakeXhr.sent).toHaveLength(3));
      const checks = sent.filter((r) => r.path.endsWith("/uploads/check")).map((r) => (r.body as { names: string[] }).names);
      expect(checks.map((names) => names.length)).toEqual([100, 50]);
      expect(checks.flat()).toEqual(files.map((file) => file.name));
      // Each waits its turn, listed meanwhile.
      expect(within(stage).getByText("Foto 150.pdf")).toBeInTheDocument();
      act(() => finishes.shift()!());
      await waitFor(() => expect(FakeXhr.sent).toHaveLength(4));
      expect(finishes).toHaveLength(3); // never more than three at once
    });

    it("reports a send that failed for good, and shows the support code", async () => {
      const { sent } = asEditor({
        "POST /api/projects/p-1/stages/2/uploads": () => ({ body: { upload_url: "https://upload.example/s1" } }),
        "POST /api/projects/p-1/stages/2/uploads/failed": () => ({
          status: 502,
          body: { error: "upload_failed" },
          headers: { "X-Request-ID": "ref-77" },
        }),
      });
      FakeXhr.answer = 403; // e.g. the office's Drive is full
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.upload(
        await within(stage).findByLabelText("Enviar arquivos para a etapa"),
        new File(["%PDF"], "Corte.pdf", { type: "application/pdf" }),
      );
      expect(await within(stage).findByRole("alert")).toHaveTextContent(
        "Não foi possível enviar o arquivo. Tente novamente; se continuar, fale com o suporte. Código de suporte: ref-77",
      );
      expect(sent.find((r) => r.path.endsWith("/uploads/failed"))?.body).toEqual({
        name: "Corte.pdf",
        size: 4,
        status: 403,
        detail: "storageQuotaExceeded",
      });
    });

    it("says a file over 100 MB is too large, without opening an upload", async () => {
      const { sent } = asEditor();
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      const big = new File(["x"], "Video.mp4", { type: "video/mp4" });
      Object.defineProperty(big, "size", { value: 101 * 1024 * 1024 });
      await userEvent.upload(await within(stage).findByLabelText("Enviar arquivos para a etapa"), big);
      expect(await within(stage).findByRole("alert")).toHaveTextContent("até 100 MB");
      expect(sent.some((r) => r.method === "POST")).toBe(false);
      expect(FakeXhr.sent).toEqual([]);
    });

    const MATCH = {
      name: "Planta.pdf",
      document: "Planta.pdf",
      current: "Planta v2.pdf",
      current_version: 2,
      saved_as: "Planta v3.pdf",
      next_version: 3,
      key: "k1",
    };

    async function dropPlanta(answer: RegExp | "Escape") {
      const { sent } = asEditor({
        "POST /api/projects/p-1/stages/2/uploads/check": () => ({ body: { matches: [MATCH] } }),
        "POST /api/projects/p-1/stages/2/uploads": () => ({ body: { upload_url: "https://upload.example/s1" } }),
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.upload(
        await within(stage).findByLabelText("Enviar arquivos para a etapa"),
        new File(["%PDF"], "Planta.pdf", { type: "application/pdf" }),
      );
      const question = await screen.findByRole("alertdialog", { name: "É uma nova versão?" });
      expect(within(question).getByText("Já existe Planta.pdf nesta etapa.")).toBeInTheDocument();
      expect(within(question).getByText("Planta v3.pdf")).toBeInTheDocument();
      expect(within(question).getByText(/como v2\./)).toBeInTheDocument();
      if (answer === "Escape") await userEvent.keyboard("{Escape}");
      else await userEvent.click(within(question).getByRole("button", { name: answer }));
      await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
      return sent;
    }

    it("asks whether a file named like one in the stage is a new version, and yes sends it as one", async () => {
      const sent = await dropPlanta(/Sim, enviar como v3/);
      expect(await screen.findByText("Arquivo enviado.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/uploads/check"))?.body).toEqual({ row_version: 4, names: ["Planta.pdf"] });
      expect(sent.find((r) => r.path.endsWith("/uploads"))?.body).toMatchObject({ name: "Planta.pdf", version_of: "k1" });
    });

    it("sends it as another file when it isn't a new version", async () => {
      const sent = await dropPlanta(/Não, é outro arquivo/);
      expect(await screen.findByText("Arquivo enviado.")).toBeInTheDocument();
      const opened = sent.find((r) => r.path.endsWith("/uploads"))?.body as Record<string, unknown>;
      expect(opened.name).toBe("Planta.pdf");
      expect(opened).not.toHaveProperty("version_of");
    });

    it("sends nothing when the question is closed", async () => {
      const sent = await dropPlanta("Escape");
      expect(sent.some((r) => r.path.endsWith("/uploads"))).toBe(false);
      expect(FakeXhr.sent).toEqual([]);
    });

    it("asks nothing about a file too large to send", async () => {
      const { sent } = asEditor();
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      const big = new File(["x"], "Planta.pdf", { type: "application/pdf" });
      Object.defineProperty(big, "size", { value: 101 * 1024 * 1024 });
      await userEvent.upload(await within(stage).findByLabelText("Enviar arquivos para a etapa"), big);
      expect(await within(stage).findByRole("alert")).toHaveTextContent("Envie arquivos de até 100 MB.");
      expect(sent.some((r) => r.path.endsWith("/uploads/check"))).toBe(false);
    });

    it("uploads a new version of a file from its menu, of the same type", async () => {
      const { sent } = asEditor({
        "POST /api/projects/p-1/stages/2/uploads": () => ({ body: { upload_url: "https://upload.example/s1" } }),
      });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      const chooser = screen.getByLabelText("Enviar nova versão") as HTMLInputElement;
      expect(chooser).toHaveAttribute("accept", ".pdf");
      const opened = vi.spyOn(chooser, "click");
      await userEvent.click(screen.getByRole("menuitem", { name: /Enviar nova versão/ }));
      expect(opened).toHaveBeenCalledTimes(1);
      await userEvent.upload(chooser, new File(["%PDF"], "planta revisada.pdf", { type: "application/pdf" }));
      expect(await screen.findByText("Nova versão de “Planta.pdf” enviada.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/uploads"))?.body).toMatchObject({
        name: "planta revisada.pdf",
        version_of: "k1",
      });
      expect(sent.some((r) => r.path.endsWith("/uploads/check"))).toBe(false); // no question: it is one
    });

    it("says why a new version of another type can't go", async () => {
      asEditor({
        "POST /api/projects/p-1/stages/2/uploads": () => ({ status: 422, body: { error: "version_type_mismatch" } }),
      });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      // A browser that ignores "accept" (or a file renamed): the app refuses it.
      const user = userEvent.setup({ applyAccept: false });
      await user.upload(screen.getByLabelText("Enviar nova versão"), new File(["x"], "Planta.dwg"));
      expect(await screen.findByText("A nova versão precisa ser do mesmo tipo do arquivo atual.")).toBeInTheDocument();
    });

    it("tells staff when two files claim the same version", async () => {
      const clashing = structuredClone(FILES);
      clashing.stages[1]!.groups[0]!.files[0] = { ...clashing.stages[1]!.groups[0]!.files[0]!, clash: true } as never;
      asStaff({ "GET /api/pages/casa-jardim/files": () => ({ body: clashing }) });
      await startEditing();
      expect(
        await screen.findByText("Outro arquivo desta pasta tem a mesma versão. Renomeie um deles no Google Drive."),
      ).toBeInTheDocument();
    });

    it("hides a file from the client from its menu", async () => {
      const { sent } = asEditor({ "POST /api/pages/casa-jardim/files/k1/hide": () => ({ status: 204 }) });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      await userEvent.click(screen.getByRole("menuitem", { name: /Ocultar do cliente/ }));
      expect(await screen.findByText(/não aparece mais para o cliente/)).toBeInTheDocument();
      expect(sent.some((r) => r.method === "POST" && r.path.endsWith("/k1/hide"))).toBe(true);
    });

    describe("an office whose files are in Unio's own storage (A50)", () => {
      const FILE = { key: "k1", name: "Planta.pdf", kind: "pdf", size: 10, modified_at: "2026-10-10T12:00:00Z", older: [] };
      const own = (extra: Parameters<typeof asEditor>[0] = {}, hidden = false) =>
        asEditor({
          "GET /api/pages/casa-jardim": () => ({
            body: { ...PAGE, staff: { project_id: "p-1", status: "active", row_version: 4, upload_max_mb: 500 } },
          }),
          "GET /api/pages/casa-jardim/files": () => ({
            body: { stages: [{ position: 2, groups: [{ folder: null, files: [{ ...FILE, hidden }] }] }] },
          }),
          "POST /api/projects/p-1/stages/2/uploads": () => ({ body: { upload_url: "https://upload.example/s1" } }),
          ...extra,
        });
      const menu = async (item: RegExp) => {
        await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
        await userEvent.click(screen.getByRole("menuitem", { name: item }));
      };

      it("says its own limit, and nothing of Drive", async () => {
        own();
        await startEditing();
        const stage = screen.getByRole("region", { name: "Levantamento" });
        // 101 MB: too large for Drive, not here.
        const large = new File(["%PDF"], "Maquete.pdf", { type: "application/pdf" });
        Object.defineProperty(large, "size", { value: 101 * 1024 * 1024 });
        await userEvent.upload(await within(stage).findByLabelText("Enviar arquivos para a etapa"), large);
        await waitFor(() => expect(FakeXhr.sent).toHaveLength(1));
        await userEvent.click(await within(stage).findByRole("button", { name: "Ações para Planta.pdf" }));
        expect(within(stage).queryByText(/Drive|_arquivados/)).toBeNull();
      });

      it("marks a file hidden from the client, and shows it again", async () => {
        const { sent } = own({ "POST /api/pages/casa-jardim/files/k1/show": () => ({ status: 204 }) }, true);
        await startEditing();
        expect(await screen.findByText("Oculto do cliente")).toBeInTheDocument();
        await menu(/Mostrar ao cliente/);
        expect(await screen.findByText("“Planta.pdf” voltou a aparecer para o cliente.")).toBeInTheDocument();
        expect(sent.some((r) => r.path.endsWith("/k1/show"))).toBe(true);
      });

      it("archives a file from its menu", async () => {
        const { sent } = own({ "POST /api/pages/casa-jardim/files/k1/archive": () => ({ status: 204 }) });
        await startEditing();
        await menu(/^Arquivar/);
        expect(await screen.findByText(/“Planta.pdf” foi arquivado/)).toBeInTheDocument();
        expect(sent.some((r) => r.path.endsWith("/k1/archive"))).toBe(true);
      });

      it("lists the archived files and restores one", async () => {
        const { sent } = own({
          "GET /api/pages/casa-jardim/archived": () => ({
            body: { files: [{ id: "f1", name: "Corte.pdf", position: 2, archived_at: "2026-10-12T12:00:00Z" }] },
          }),
          "POST /api/pages/casa-jardim/archived/f1/restore": () => ({ status: 204 }),
        });
        await startEditing();
        await userEvent.click(await screen.findByRole("button", { name: "Arquivos arquivados" }));
        const dialog = await screen.findByRole("dialog", { name: "Arquivos arquivados" });
        await userEvent.click(await within(dialog).findByRole("button", { name: "Restaurar Corte.pdf" }));
        expect(await within(dialog).findByText("Nenhum arquivo arquivado.")).toBeInTheDocument();
        expect(sent.some((r) => r.path.endsWith("/archived/f1/restore"))).toBe(true);
      });
    });

    it("offers none of it to an office on Drive", async () => {
      asEditor();
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      expect(screen.queryByRole("menuitem", { name: /^Arquivar/ })).toBeNull();
      expect(screen.queryByRole("button", { name: "Arquivos arquivados" })).toBeNull();
    });

    it("says every version of a document was hidden, as the server hides them all", async () => {
      const versioned = {
        stages: [
          {
            position: 2,
            groups: [
              {
                folder: null,
                files: [
                  {
                    ...FILES.stages[1]!.groups[0]!.files[0]!,
                    version: 2,
                    older: [{ key: "k0", name: "Planta.pdf", kind: "pdf", size: 10, modified_at: "2026-10-01T12:00:00Z", older: [] }],
                  },
                ],
              },
            ],
          },
        ],
      };
      asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: versioned }),
        "POST /api/pages/casa-jardim/files/k1/hide": () => ({ status: 204 }),
      });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      await userEvent.click(screen.getByRole("menuitem", { name: /Ocultar do cliente/ }));
      expect(await screen.findByText(/“Planta.pdf” e suas versões anteriores não aparecem mais/)).toBeInTheDocument();
    });

    it("renames a file from its menu: the name only, its extension kept", async () => {
      const { sent } = asEditor({ "POST /api/pages/casa-jardim/files/k1/rename": () => ({ status: 204 }) });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      await userEvent.click(screen.getByRole("menuitem", { name: "Renomear" }));
      const dialog = screen.getByRole("dialog", { name: "Renomear" });
      const field = within(dialog).getByLabelText("Nome do arquivo");
      expect(field).toHaveValue("Planta");
      expect(within(dialog).getByText("A extensão .pdf é mantida.")).toBeInTheDocument();
      await userEvent.clear(field);
      await userEvent.type(field, "Planta térreo{Enter}");
      expect(await screen.findByText("Arquivo renomeado para “Planta térreo.pdf”.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/k1/rename"))?.body).toEqual({ name: "Planta térreo" });
    });

    it("keeps the rename dialog open, saying why, when the server refuses the name", async () => {
      asEditor({
        "POST /api/pages/casa-jardim/files/k1/rename": () => ({ status: 409, body: { error: "file_name_taken" } }),
      });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      await userEvent.click(screen.getByRole("menuitem", { name: "Renomear" }));
      const dialog = screen.getByRole("dialog", { name: "Renomear" });
      await userEvent.clear(within(dialog).getByLabelText("Nome do arquivo"));
      await userEvent.type(within(dialog).getByLabelText("Nome do arquivo"), "Corte{Enter}");
      expect(await screen.findByText("Já existe um arquivo com esse nome aqui. Escolha outro nome.")).toBeInTheDocument();
      expect(screen.getByRole("dialog", { name: "Renomear" })).toBeInTheDocument();
    });

    it("closes a file's menu with a click outside it", async () => {
      asEditor();
      await startEditing();
      const button = await screen.findByRole("button", { name: "Ações para Planta.pdf" });
      await userEvent.click(button);
      expect(screen.getByRole("menu")).toBeInTheDocument();
      await userEvent.click(document.body);
      expect(screen.queryByRole("menu")).toBeNull();
      expect(button).toHaveAttribute("aria-expanded", "false");
    });

    it("explains how to hide a file not sent through the site", async () => {
      asEditor({
        "POST /api/pages/casa-jardim/files/k1/hide": () => ({ status: 409, body: { error: "file_not_ours" } }),
      });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      await userEvent.click(screen.getByRole("menuitem", { name: /Ocultar do cliente/ }));
      expect(await screen.findByText(/renomeie na pasta da etapa cada versão dele começando com _/)).toBeInTheDocument();
    });

    it("moves a file to another stage, offering every stage but its own", async () => {
      const { sent } = asEditor({ "POST /api/pages/casa-jardim/files/k1/move": () => ({ status: 204 }) });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      await userEvent.click(screen.getByRole("menuitem", { name: "Mover para…" }));
      const stages = screen.getByRole("menu", { name: "Mover “Planta.pdf” para" });
      expect(within(stages).getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
        "01 Briefing",
        "03 Estudo Preliminar",
        "Voltar",
      ]); // Planta.pdf is in 02 Levantamento
      await userEvent.click(within(stages).getByRole("menuitem", { name: "03 Estudo Preliminar" }));
      expect(await screen.findByText("“Planta.pdf” foi movido para Estudo Preliminar.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/k1/move"))?.body).toEqual({ position: 3, row_version: 4 });
    });

    it("explains how to move a file not sent through the site", async () => {
      asEditor({
        "POST /api/pages/casa-jardim/files/k1/move": () => ({ status: 409, body: { error: "file_not_ours_to_move" } }),
      });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      await userEvent.click(screen.getByRole("menuitem", { name: "Mover para…" }));
      await userEvent.click(screen.getByRole("menuitem", { name: "01 Briefing" }));
      expect(await screen.findByText(/mova-o para a pasta da outra etapa/)).toBeInTheDocument();
    });

    // Levantamento with an empty section "Plantas", as staff are sent it (clients never are).
    const withSection = () => {
      const files = structuredClone(FILES);
      files.stages[1]!.groups.push({ folder: "Plantas", files: [] } as never);
      return files;
    };

    it("makes a section of a stage from its name", async () => {
      let made = false; // the next listing has it
      const { sent } = asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: made ? withSection() : FILES }),
        "POST /api/projects/p-1/stages/2/folders": () => {
          made = true;
          return { status: 204 };
        },
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.click(await within(stage).findByRole("button", { name: "+ Nova seção" }));
      await userEvent.type(within(stage).getByLabelText("Nome da seção"), " Plantas {Enter}");
      expect(await screen.findByText("Seção “Plantas” criada.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/stages/2/folders"))?.body).toEqual({ row_version: 4, name: "Plantas" });
      expect(await within(stage).findByRole("heading", { name: "Plantas" })).toBeInTheDocument();
      // Closed again, with no "already has one" for the section it just made.
      expect(within(stage).getByRole("button", { name: "+ Nova seção" })).toBeInTheDocument();
      expect(within(stage).queryByText("Esta etapa já tem uma seção com esse nome.")).toBeNull();
    });

    it("makes a section while Editar etapa is open without saving or closing the stage", async () => {
      const { sent } = asEditor({ "POST /api/projects/p-1/stages/2/folders": () => ({ status: 204 }) });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.click(within(stage).getByRole("button", { name: "Editar etapa Levantamento" }));
      await userEvent.type(await within(stage).findByLabelText("Nome da etapa"), " II");
      await userEvent.click(await within(stage).findByRole("button", { name: "+ Nova seção" }));
      await userEvent.type(within(stage).getByLabelText("Nome da seção"), "Plantas{Enter}");
      expect(await screen.findByText("Seção “Plantas” criada.")).toBeInTheDocument();
      expect(sent.filter((r) => r.method !== "GET").map((r) => r.path)).toEqual(["/api/projects/p-1/stages/2/folders"]);
      expect(within(stage).getByLabelText("Nome da etapa")).toHaveValue("Levantamento II"); // still editing
      // Escape closes only the section's form, too.
      await userEvent.click(within(stage).getByRole("button", { name: "+ Nova seção" }));
      await userEvent.keyboard("{Escape}");
      expect(within(stage).getByLabelText("Nome da etapa")).toHaveValue("Levantamento II");
      expect(within(stage).getByRole("button", { name: "+ Nova seção" })).toBeInTheDocument();
    });

    it("lets the section box's buttons work from the keyboard", async () => {
      const { sent } = asEditor({ "POST /api/projects/p-1/stages/2/folders": () => ({ status: 204 }) });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.click(await within(stage).findByRole("button", { name: "+ Nova seção" }));
      await userEvent.type(within(stage).getByLabelText("Nome da seção"), "Plantas");
      within(stage).getByRole("button", { name: "Adicionar" }).focus();
      await userEvent.keyboard("{Enter}");
      expect(await screen.findByText("Seção “Plantas” criada.")).toBeInTheDocument();
      expect(sent.filter((r) => r.path.endsWith("/folders"))).toHaveLength(1);
      await userEvent.click(within(stage).getByRole("button", { name: "+ Nova seção" }));
      within(stage).getByRole("button", { name: "Cancelar" }).focus();
      await userEvent.keyboard("{Enter}");
      expect(within(stage).getByRole("button", { name: "+ Nova seção" })).toBeInTheDocument();
    });

    // Levantamento with sections "Plantas" (Corte.pdf in it) and "Renders" (empty).
    const withSections = () => {
      const files = withSection();
      const corte = { ...files.stages[1]!.groups[0]!.files[0]!, key: "k9", name: "Corte.pdf", older: [] };
      files.stages[1]!.groups[1] = { folder: "Plantas", files: [corte] } as never;
      files.stages[1]!.groups.push({ folder: "Renders", files: [] } as never);
      return files;
    };

    it("renames a section from its menu, refusing another section's name", async () => {
      const { sent } = asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: withSections() }),
        "POST /api/projects/p-1/stages/2/folders/rename": () => ({ status: 204 }),
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      const box = (await within(stage).findByRole("heading", { name: "Plantas" })).closest("details")!;
      await userEvent.click(await within(stage).findByRole("button", { name: "Ações da seção Plantas" }));
      expect(box).toHaveAttribute("open"); // the click opened the menu, not folded the section
      await userEvent.click(screen.getByRole("menuitem", { name: "Renomear seção" }));
      const dialog = screen.getByRole("dialog", { name: "Renomear seção" });
      const field = within(dialog).getByLabelText("Nome da seção");
      expect(field).toHaveValue("Plantas");
      await userEvent.clear(field);
      await userEvent.type(field, "renders");
      expect(within(dialog).getByText("Esta etapa já tem uma seção com esse nome.")).toBeInTheDocument();
      expect(within(dialog).getByRole("button", { name: "Salvar" })).toBeDisabled();
      await userEvent.clear(field);
      await userEvent.type(field, "Plantas executivas{Enter}");
      expect(await screen.findByText("Seção renomeada para “Plantas executivas”.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/folders/rename"))?.body).toEqual({
        row_version: 4,
        name: "Plantas",
        new_name: "Plantas executivas",
      });
    });

    it("hides a section once confirmed, saying its files stay in Drive", async () => {
      const { sent } = asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: withSections() }),
        "POST /api/projects/p-1/stages/2/folders/hide": () => ({ status: 204 }),
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.click(await within(stage).findByRole("button", { name: "Ações da seção Plantas" }));
      await userEvent.click(screen.getByRole("menuitem", { name: /Ocultar seção/ }));
      const ask = screen.getByRole("alertdialog", { name: "Ocultar a seção “Plantas”?" });
      expect(ask).toHaveTextContent("A seção e o seu arquivo deixarão de aparecer na página");
      expect(ask).toHaveTextContent("A pasta “Plantas” vai, com o arquivo, para a pasta “_arquivados” da etapa");
      expect(ask).toHaveTextContent("mova a pasta no Google Drive de volta para a pasta da etapa");
      await userEvent.click(within(ask).getByRole("button", { name: "Ocultar seção" }));
      expect(await screen.findByText("Seção “Plantas” ocultada.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/folders/hide"))?.body).toEqual({ row_version: 4, name: "Plantas" });
    });

    it("says an empty section's folder stays in Drive too", async () => {
      asEditor({ "GET /api/pages/casa-jardim/files": () => ({ body: withSections() }) });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.click(await within(stage).findByRole("button", { name: "Ações da seção Renders" }));
      await userEvent.click(screen.getByRole("menuitem", { name: /Ocultar seção/ }));
      expect(screen.getByRole("alertdialog")).toHaveTextContent("A pasta “Renders” vai para a pasta “_arquivados” da etapa, no Google Drive.");
    });

    it("renames a section while Editar etapa is open without saving or closing the stage", async () => {
      const { sent } = asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: withSections() }),
        "POST /api/projects/p-1/stages/2/folders/rename": () => ({ status: 204 }),
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await userEvent.click(within(stage).getByRole("button", { name: "Editar etapa Levantamento" }));
      await userEvent.type(await within(stage).findByLabelText("Nome da etapa"), " II");
      await userEvent.click(await within(stage).findByRole("button", { name: "Ações da seção Plantas" }));
      await userEvent.click(screen.getByRole("menuitem", { name: "Renomear seção" }));
      await userEvent.type(within(screen.getByRole("dialog")).getByLabelText("Nome da seção"), " 2{Enter}");
      expect(await screen.findByText("Seção renomeada para “Plantas 2”.")).toBeInTheDocument();
      expect(sent.filter((r) => r.method !== "GET").map((r) => r.path)).toEqual(["/api/projects/p-1/stages/2/folders/rename"]);
      expect(within(stage).getByLabelText("Nome da etapa")).toHaveValue("Levantamento II");
      // Escape in the menu's question closes the question only.
      await userEvent.click(within(stage).getByRole("button", { name: "Ações da seção Plantas" }));
      await userEvent.click(screen.getByRole("menuitem", { name: /Ocultar seção/ }));
      await userEvent.keyboard("{Escape}");
      expect(screen.queryByRole("alertdialog")).toBeNull();
      expect(within(stage).getByLabelText("Nome da etapa")).toHaveValue("Levantamento II");
    });

    /** A drag as the browser carries it: what the card put in, read back on the drop. */
    function dragData() {
      const data = new Map<string, string>();
      return {
        setData: (type: string, value: string) => void data.set(type, value),
        getData: (type: string) => data.get(type) ?? "",
        get types() {
          return [...data.keys()];
        },
        files: [] as File[],
        effectAllowed: "all",
        dropEffect: "none",
      };
    }
    const card = (name: string) => screen.getByRole("button", { name: `Abrir ${name}` }).closest(".file")!;

    it("never uploads a picture dragged from the page, only files from the computer", async () => {
      // A browser drags a card's picture as a file of its own ("thumb"): dropped on
      // a stage, it was uploaded as "thumb.png" (Alinea, Nov 2026).
      const { sent } = asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: withSections() }),
        "POST /api/projects/p-1/stages/2/uploads": () => ({ body: { upload_url: "https://upload.example/s1" } }),
        "POST /api/pages/casa-jardim/files/k1/move": () => ({ status: 204 }),
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await within(stage).findByRole("heading", { name: "Renders" });
      for (const picture of document.querySelectorAll(".file__thumb img")) {
        expect(picture).toHaveAttribute("draggable", "false"); // a drag on it is the card's
      }
      const thumb = new File(["png"], "thumb.png", { type: "image/png" });
      const fromPage = Object.assign(dragData(), { files: [thumb] });
      fromPage.setData("Files", "");
      fireEvent.dragStart(card("Planta.pdf").querySelector(".file__thumb") ?? card("Planta.pdf"), {
        dataTransfer: fromPage,
      });
      fireEvent.dragOver(stage, { dataTransfer: fromPage });
      fireEvent.drop(stage, { dataTransfer: fromPage });
      fireEvent.dragEnd(card("Planta.pdf"), { dataTransfer: fromPage });
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(sent.some((r) => r.path.endsWith("/uploads"))).toBe(false);
      // From the computer (no drag began on the page): uploaded as before.
      const fromComputer = Object.assign(dragData(), { files: [new File(["%PDF"], "Corte.pdf", { type: "application/pdf" })] });
      fromComputer.setData("Files", "");
      fireEvent.dragOver(stage, { dataTransfer: fromComputer });
      fireEvent.drop(stage, { dataTransfer: fromComputer });
      expect(await screen.findByText("Arquivo enviado.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/uploads"))?.body).toMatchObject({ name: "Corte.pdf" });
    });

    it("moves a file by dragging its card into a section or onto another stage", async () => {
      const { sent } = asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: withSections() }),
        "POST /api/pages/casa-jardim/files/k1/move": () => ({ status: 204 }),
      });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      const renders = (await within(stage).findByRole("heading", { name: "Renders" })).closest("details")!;
      const drag = dragData();
      fireEvent.dragStart(card("Planta.pdf"), { dataTransfer: drag });
      fireEvent.dragOver(renders, { dataTransfer: drag });
      expect(renders).toHaveClass("is-drop-target");
      expect(stage).not.toHaveClass("is-drop-target"); // only the section it's over
      fireEvent.drop(renders, { dataTransfer: drag });
      expect(await screen.findByText("“Planta.pdf” foi movido para Levantamento › Renders.")).toBeInTheDocument();
      expect(renders).not.toHaveClass("is-drop-target");
      // Onto another stage, closed or not: its top level.
      const other = dragData();
      const briefing = screen.getByRole("region", { name: "Briefing" });
      fireEvent.dragStart(card("Planta.pdf"), { dataTransfer: other });
      fireEvent.dragOver(briefing, { dataTransfer: other });
      fireEvent.drop(briefing, { dataTransfer: other });
      await screen.findByText("“Planta.pdf” foi movido para Briefing.");
      expect(sent.filter((r) => r.path.endsWith("/k1/move")).map((r) => r.body)).toEqual([
        { position: 2, row_version: 4, folder: "Renders" },
        { position: 1, row_version: 4 },
      ]);
    });

    it("moves nothing when a card is dropped where it already is, or files come from the computer", async () => {
      const { sent } = asEditor({ "GET /api/pages/casa-jardim/files": () => ({ body: withSections() }) });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await within(stage).findByRole("heading", { name: "Plantas" });
      const drag = dragData();
      fireEvent.dragStart(card("Planta.pdf"), { dataTransfer: drag }); // in the stage itself, no section
      fireEvent.dragOver(stage, { dataTransfer: drag });
      fireEvent.drop(stage, { dataTransfer: drag });
      // A file from the computer carries no card: the stage doesn't take it as a move.
      const outside = dragData();
      outside.files = [new File(["%PDF"], "Novo.pdf")];
      fireEvent.dragOver(stage, { dataTransfer: outside });
      expect(stage).not.toHaveClass("is-drop-target");
      fireEvent.drop(stage, { dataTransfer: outside });
      await new Promise((resolve) => setTimeout(resolve, 50));
      expect(sent.some((r) => r.path.endsWith("/move"))).toBe(false);
    });

    it("lets file cards be dragged only in edit mode", async () => {
      asEditor();
      await screen.findByRole("button", { name: "Abrir Planta.pdf" });
      expect(card("Planta.pdf")).toHaveAttribute("draggable", "false");
      await startEditing();
      expect(card("Planta.pdf")).toHaveAttribute("draggable", "true");
    });

    it("refuses a section name the stage already has, before asking", async () => {
      const { sent } = asEditor({ "GET /api/pages/casa-jardim/files": () => ({ body: withSection() }) });
      await startEditing();
      const stage = screen.getByRole("region", { name: "Levantamento" });
      await within(stage).findByRole("heading", { name: "Plantas" });
      await userEvent.click(within(stage).getByRole("button", { name: "+ Nova seção" }));
      await userEvent.type(within(stage).getByLabelText("Nome da seção"), "plantas");
      expect(within(stage).getByText("Esta etapa já tem uma seção com esse nome.")).toBeInTheDocument();
      expect(within(stage).getByRole("button", { name: "Adicionar" })).toBeDisabled();
      await userEvent.keyboard("{Enter}");
      expect(sent.some((r) => r.path.endsWith("/folders"))).toBe(false);
    });

    it("shows an empty section only in edit mode, with a chooser that sends into it", async () => {
      const { sent } = asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: withSection() }),
        "POST /api/projects/p-1/stages/2/uploads/check": () => ({ body: { matches: [] } }),
        "POST /api/projects/p-1/stages/2/uploads": () => ({ body: { upload_url: "https://upload.example/s1" } }),
      });
      const stage = await screen.findByRole("region", { name: "Levantamento" });
      await within(stage).findByText("Planta.pdf");
      expect(within(stage).queryByRole("heading", { name: "Plantas" })).toBeNull(); // as clients see it
      await startEditing();
      expect(await within(stage).findByRole("heading", { name: "Plantas" })).toBeInTheDocument();
      expect(within(stage).getByText(/Nenhum arquivo nesta seção ainda/)).toBeInTheDocument();
      // Each section is a box with its chooser inside; the stage's own comes last.
      await waitFor(() => expect(document.getElementById("up-2")).not.toBeNull()); // loads on its own
      const ownDrop = document.getElementById("up-2")!; // the stage's own chooser
      const heading = within(stage).getByRole("heading", { name: "Plantas" });
      expect(ownDrop.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
      const box = heading.closest("details")!;
      expect(box).toHaveAttribute("open"); // open at first, folds from its title
      expect(box).toContainElement(within(stage).getByLabelText("Enviar arquivos para a seção Plantas"));
      expect(box).not.toContainElement(ownDrop);
      await userEvent.upload(
        within(stage).getByLabelText("Enviar arquivos para a seção Plantas"),
        new File(["%PDF"], "Corte.pdf", { type: "application/pdf" }),
      );
      expect(await screen.findByText("Arquivo enviado.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/uploads/check"))?.body).toEqual({
        row_version: 4,
        names: ["Corte.pdf"],
        folder: "Plantas",
      });
      expect(sent.find((r) => r.path.endsWith("/uploads"))?.body).toMatchObject({ name: "Corte.pdf", folder: "Plantas" });
    });

    it("moves a file into a section, its own stage's too", async () => {
      const { sent } = asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: withSection() }),
        "POST /api/pages/casa-jardim/files/k1/move": () => ({ status: 204 }),
      });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      await userEvent.click(screen.getByRole("menuitem", { name: "Mover para…" }));
      const places = screen.getByRole("menu", { name: "Mover “Planta.pdf” para" });
      expect(within(places).getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
        "01 Briefing",
        "02 Levantamento › Plantas", // not "02 Levantamento": it's there now
        "03 Estudo Preliminar",
        "Voltar",
      ]);
      await userEvent.click(within(places).getByRole("menuitem", { name: "02 Levantamento › Plantas" }));
      expect(await screen.findByText("“Planta.pdf” foi movido para Levantamento › Plantas.")).toBeInTheDocument();
      expect(sent.find((r) => r.path.endsWith("/k1/move"))?.body).toEqual({ position: 2, row_version: 4, folder: "Plantas" });
    });

    it("makes an image the cover, and offers it only for images", async () => {
      const image = { key: "k2", name: "Terreno.jpg", kind: "image", size: 10, modified_at: "2026-10-11T12:00:00Z", older: [] };
      const withImage = {
        ...FILES,
        stages: [FILES.stages[0], { position: 2, groups: [{ folder: null, files: [...FILES.stages[1]!.groups[0]!.files, image] }] }, FILES.stages[2]],
      };
      const { sent } = asEditor({
        "GET /api/pages/casa-jardim/files": () => ({ body: withImage }),
        "PUT /api/projects/p-1/cover": () => ({ body: {} }),
      });
      await startEditing();
      await userEvent.click(await screen.findByRole("button", { name: "Ações para Planta.pdf" }));
      expect(screen.queryByRole("menuitem", { name: "Definir como capa" })).toBeNull(); // a PDF
      await userEvent.click(screen.getByRole("button", { name: "Ações para Terreno.jpg" }));
      await userEvent.click(screen.getByRole("menuitem", { name: "Definir como capa" }));
      // Cropped to the cover's shape first, from the image on the page.
      const crop = await screen.findByRole("dialog", { name: "Ajustar a capa" });
      expect(imageCrop.loadImage).toHaveBeenCalledWith(expect.stringContaining("/api/pages/casa-jardim/files/k2?inline=true"));
      await userEvent.click(await within(crop).findByRole("button", { name: "Usar recorte" }));
      expect(await screen.findByText("“Terreno.jpg” agora é a capa do projeto.")).toBeInTheDocument();
      expect(sent.some((r) => r.method === "PUT" && r.path === "/api/projects/p-1/cover")).toBe(true);
      expect(imageCrop.cropToFile).toHaveBeenCalledWith(expect.anything(), expect.anything(), imageCrop.COVER_OUTPUT, "capa.jpg");
    });

    it("shows neither to someone viewing as the client", async () => {
      asEditor();
      await screen.findByRole("button", { name: "Abrir Planta.pdf" });
      expect(screen.queryByLabelText("Enviar arquivos para a etapa")).toBeNull();
      expect(screen.queryByRole("button", { name: "Ações para Planta.pdf" })).toBeNull();
    });
  });

  it("says when someone else changed the project meanwhile", async () => {
    asStaff({ "PUT /api/projects/p-1/stages/2/notes": () => ({ status: 409, body: { error: "project_changed" } }) });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar recado" }));
    await userEvent.type(await screen.findByLabelText("Recado da etapa"), " Até sexta.");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    expect(await screen.findByText(/alterado por outra pessoa/)).toBeInTheDocument();
  });

  it("schedules the meeting on the office's clock", async () => {
    const { sent } = asStaff({ "PUT /api/projects/p-1/meeting": () => ({ status: 204 }) });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar reunião" }));
    // The existing meeting (19:00 UTC) shows as 16:00, São Paulo's time.
    expect(await screen.findByRole("group", { name: "Início" })).toHaveTextContent("16:00");
    expect(screen.getByRole("group", { name: "Data" })).toHaveTextContent("21/10/2026");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Salvo.");
    expect(sent.find((r) => r.method === "PUT")?.body).toMatchObject({
      row_version: 4,
      title: "Apresentação",
      day: "2026-10-21",
      start: "16:00",
      end: "17:00",
    });
  });

  it("asks before removing the meeting, saying subscribed clients will be emailed", async () => {
    window.history.pushState({}, "", "/casa-jardim");
    const sent = fakeApi({
      "GET /api/tenant": () => ({ body: TENANT }),
      "GET /api/me": () => ({ body: { name: "Ana", email: "ana@alinea.example", csrf_token: "csrf-9" } }),
      "GET /api/pages/casa-jardim": () => ({
        body: {
          ...PAGE,
          staff: { project_id: "p-1", status: "active", row_version: 4, recipients: [{ email: "ana@exemplo.com.br", subscribed: true }] },
        },
      }),
      "DELETE /api/projects/p-1/meeting": () => ({ status: 204 }),
    });
    render(<ClientApp />);
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar reunião" }));
    await userEvent.click(await screen.findByRole("button", { name: "Remover reunião" }));
    let ask = screen.getByRole("alertdialog", { name: "Remover a reunião?" });
    expect(ask).toHaveTextContent("“Apresentação” deixará de aparecer na página do projeto.");
    expect(ask).toHaveTextContent("Clientes inscritos neste projeto serão notificados por e-mail.");
    await userEvent.click(within(ask).getByRole("button", { name: "Cancelar" }));
    expect(sent.some((r) => r.method === "DELETE")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Remover reunião" }));
    ask = screen.getByRole("alertdialog", { name: "Remover a reunião?" });
    await userEvent.click(within(ask).getByRole("button", { name: "Remover reunião" }));
    await waitFor(() => expect(sent.find((r) => r.method === "DELETE")?.query).toBe("?row_version=4"));
  });

  it("asks whether the meeting is in person or online, and saves only that one's place", async () => {
    const { sent } = asStaff({ "PUT /api/projects/p-1/meeting": () => ({ status: 204 }) });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar reunião" }));
    // It has a video link: online, with the link's field and not the place's.
    expect(await screen.findByRole("radio", { name: "On-line" })).toBeChecked();
    expect(screen.getByLabelText("Link da videochamada")).toHaveValue("https://meet.example/abc");
    expect(screen.queryByLabelText("Local")).toBeNull();
    await userEvent.click(screen.getByRole("radio", { name: "Presencial" }));
    expect(screen.queryByLabelText("Link da videochamada")).toBeNull();
    await userEvent.clear(screen.getByLabelText("Local"));
    await userEvent.type(screen.getByLabelText("Local"), "Escritório");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Salvo.");
    expect(sent.find((r) => r.method === "PUT")?.body).toMatchObject({ location: "Escritório", link: null });
  });

  it("doesn't save an online meeting without its link, so it never reopens as in person", async () => {
    const { sent } = asStaff({ "PUT /api/projects/p-1/meeting": () => ({ status: 204 }) });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar reunião" }));
    await userEvent.clear(await screen.findByLabelText("Link da videochamada"));
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    expect(screen.getByLabelText("Link da videochamada")).toBeInvalid();
    expect(sent.filter((r) => r.method === "PUT")).toEqual([]);
  });

  it("picks the meeting's day from a month and types its times, sending the same strings", async () => {
    const { sent } = asStaff({ "PUT /api/projects/p-1/meeting": () => ({ status: 204 }) });
    await startEditing();
    await userEvent.click(screen.getByRole("button", { name: "Editar reunião" }));
    await userEvent.click(await screen.findByRole("button", { name: /^Escolher no calendário/ }));
    const month = await screen.findByRole("dialog");
    expect(within(month).getByRole("heading")).toHaveTextContent("outubro de 2026"); // the office's language
    await userEvent.click(within(month).getByRole("button", { name: /23 de outubro de 2026/ }));
    expect(screen.getByRole("group", { name: "Data" })).toHaveTextContent("23/10/2026");
    const [hour] = within(screen.getByRole("group", { name: "Início" })).getAllByRole("spinbutton");
    await userEvent.click(hour!);
    await userEvent.keyboard("09");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Salvo.");
    expect(sent.find((r) => r.method === "PUT")?.body).toMatchObject({ day: "2026-10-23", start: "09:00", end: "17:00" });
  });

  describe("completing or reopening a stage asks first (A32)", () => {
    const progress = (recipients: { email: string; subscribed: boolean }[]) =>
      asStaff({
        "GET /api/pages/casa-jardim": () => ({
          body: { ...PAGE, staff: { project_id: "p-1", status: "active", row_version: 4, recipients } },
        }),
        ...Object.fromEntries(
          PAGE.stages.map((stage) => [`PUT /api/projects/p-1/stages/${stage.position}/completion`, () => ({ status: 204 })]),
        ),
      });
    const put = (sent: { method: string; path: string; body?: unknown }[]) =>
      sent.filter((r) => r.method === "PUT" && r.path.endsWith("/completion")).map((r) => [r.path, r.body]);
    const stage = (index: number) => document.getElementById(`stage-${index}`)!;

    it("completes any open stage only once confirmed, saying clients get an email", async () => {
      const { sent } = progress([{ email: "ana@exemplo.com.br", subscribed: true }]);
      await startEditing();
      // Estudo Preliminar, after an open stage: the order doesn't matter.
      const complete = await within(stage(2)).findByRole("button", { name: "Marcar como concluída" });
      await userEvent.click(complete);
      let ask = screen.getByRole("alertdialog", { name: "Concluir “Estudo Preliminar”?" });
      expect(ask).toHaveTextContent("A etapa será marcada como concluída para o cliente. Você poderá reabri-la depois.");
      expect(ask).toHaveTextContent("serão notificados por e-mail");
      await userEvent.click(within(ask).getByRole("button", { name: "Cancelar" }));
      expect(put(sent)).toEqual([]);
      await userEvent.click(complete);
      ask = screen.getByRole("alertdialog");
      await userEvent.click(within(ask).getByRole("button", { name: "Concluir etapa" }));
      await waitFor(() =>
        expect(put(sent)).toEqual([["/api/projects/p-1/stages/3/completion", { row_version: 4, completed: true }]]),
      );
      expect(await screen.findByText("Etapa “Estudo Preliminar” concluída.")).toBeInTheDocument();
      await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    });

    it("says nothing about emails when nobody gets the updates", async () => {
      progress([{ email: "ana@exemplo.com.br", subscribed: false }]);
      await startEditing();
      await userEvent.click(await within(stage(1)).findByRole("button", { name: "Marcar como concluída" }));
      expect(screen.getByRole("alertdialog")).not.toHaveTextContent("e-mail");
      await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancelar" }));
      await userEvent.click(await within(stage(0)).findByRole("button", { name: "Reabrir etapa" }));
      expect(screen.getByRole("alertdialog")).not.toHaveTextContent("e-mail");
    });

    it("reopens a completed stage once confirmed, saying clients get an email", async () => {
      const { sent } = progress([{ email: "ana@exemplo.com.br", subscribed: true }]);
      await startEditing();
      await userEvent.click(await within(stage(0)).findByRole("button", { name: "Reabrir etapa" }));
      const ask = screen.getByRole("alertdialog", { name: "Reabrir “Briefing”?" });
      expect(ask).toHaveTextContent("A etapa voltará a constar como em aberto para o cliente.");
      expect(ask).toHaveTextContent("serão notificados por e-mail");
      expect(put(sent)).toEqual([]);
      await userEvent.click(within(ask).getByRole("button", { name: "Reabrir etapa" }));
      await waitFor(() =>
        expect(put(sent)).toEqual([["/api/projects/p-1/stages/1/completion", { row_version: 4, completed: false }]]),
      );
    });
  });

  it("offers the file search with the stages even before any file", async () => {
    asStaff();
    expect(await screen.findByLabelText("Buscar arquivos")).toBeInTheDocument();
  });
});

describe("formatting", () => {
  it("reads the page from the address", () => {
    expect(slugFromPath("/casa-jardim")).toBe("casa-jardim");
    expect(slugFromPath("/casa-jardim/")).toBe("casa-jardim");
  });

  it("shows areas, dates and text as the design does", () => {
    expect(detailValue({ key: "a", label: "Área", type: "area", value: 148.5 }, "pt-BR")).toBe("148,5 m²");
    expect(detailValue({ key: "d", label: "Início", type: "date", value: "2026-03-02" }, "pt-BR")).toBe("02/03/2026");
    expect(detailValue({ key: "l", label: "Local", type: "text", value: "Florianópolis" }, "pt-BR")).toBe("FLORIANÓPOLIS");
  });

  it("puts the meeting in the office's time zone", () => {
    const when = meetingWhen(PAGE.next_meeting!, "pt-BR", "America/Sao_Paulo");
    expect(when).toEqual({ day: "qua. 21/10/2026", time: "16:00 – 17:00" });
  });

  it("fills in Google Calendar's new event", () => {
    const link = new URL(googleCalendarLink(PAGE.next_meeting!, "Casa Jardim", "https://a.example/casa"));
    expect(link.searchParams.get("dates")).toBe("20261021T190000Z/20261021T200000Z");
    expect(link.searchParams.get("text")).toBe("Apresentação · Casa Jardim");
    expect(link.searchParams.get("location")).toBe("Online");
  });

  it("turns '- ' lines into a list", () => {
    expect(paragraphs(PAGE.description)).toEqual([
      { kind: "p", text: "Residência no alto." },
      { kind: "ul", items: ["Concreto aparente", "Brises de madeira"] },
    ]);
  });
});


describe("Atualizações (A28)", () => {
  const update = (id: string, kind: string, stage: number | null, name: string | null = null, at = "2026-10-15T12:00:00Z") => ({
    id,
    kind,
    occurred_at: at,
    stage_position: stage,
    name,
  }) as never;
  const t = (key: string) => key;

  it("words each change as the page shows it now", () => {
    const entries = entriesFor(
      PAGE,
      [
        update("1", "file_published", 2, "Planta.pdf"),
        update("2", "note_changed", 2), // stage 2's note: "Medidas conferidas."
        update("3", "note_changed", 2), // an older note of the same stage: once
        update("4", "meeting_changed", null),
        update("5", "meeting_scheduled", null), // older meeting news: once
        update("12", "stage_reopened", 2), // Levantamento, open now
        update("13", "stage_reopened", 1), // Briefing was completed again since: left out
        update("6", "stage_completed", 2), // Levantamento was reopened since: left out
        update("7", "stage_completed", 1),
        update("8", "stage_completed", 1), // completed before too: once
        update("9", "stage_advanced", 2), // the old progress, before stages completed on their own: left out
        update("10", "project_completed", null), // not completed now: left out
        update("11", "note_changed", 1), // stage 1 has no note now: left out
      ],
      t,
      "pt-BR",
    );
    expect(entries.map((e) => [e.title, e.context, e.target])).toEqual([
      ["Planta.pdf", "02 Levantamento", 1],
      ["updates.note", "Medidas conferidas.", 1],
      ["updates.meetingChanged", expect.stringContaining("Apresentação"), "meeting"],
      ["updates.stageReopened", "02 Levantamento", 1],
      ["updates.stageCompleted", "01 Briefing", 0],
    ]);
  });

  it("says a meeting was cancelled when there is none now", () => {
    const entries = entriesFor({ ...PAGE, next_meeting: null }, [update("1", "meeting_cleared", null, "Visita")], t, "pt-BR");
    expect(entries.map((e) => [e.title, e.context, e.target])).toEqual([["updates.meetingCancelled", "Visita", null]]);
  });

  it("shows how many are unread, opens a stage, and remembers what was read", async () => {
    localStorage.clear();
    const files = {
      stages: [],
      updates: [update("u1", "file_published", 1, "Briefing.pdf"), update("u2", "note_changed", 2)],
    };
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: files }),
    });
    const bell = await screen.findByLabelText("Últimas atualizações, 2 não lidas");
    await userEvent.click(bell);
    const panel = screen.getByRole("region", { name: "Últimas atualizações" });
    await userEvent.click(within(panel).getAllByRole("button", { name: /Ver etapa/ })[0]!);
    expect(screen.getByRole("button", { name: "Etapa aberta: Briefing" })).toBeInTheDocument(); // stage 1 now open
    await userEvent.click(bell);
    await userEvent.click(within(panel).getByRole("button", { name: "Marcar todas como lidas" }));
    expect(screen.getByLabelText("Últimas atualizações: todas lidas")).toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem("updates-read:casa-jardim")!)).toEqual(["u1", "u2"]);
  });

  it("says when there is nothing yet", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: { stages: [], updates: [] } }),
    });
    await userEvent.click(await screen.findByLabelText("Últimas atualizações: todas lidas"));
    expect(screen.getByText(/Ainda não há atualizações/)).toBeInTheDocument();
  });
});

describe("the page's file tools", () => {
  const file = (key: string, name: string, kind: string, at: string) =>
    ({ key, name, kind, size: 10, modified_at: at, older: [] }) as never;
  const FILES = {
    stages: [
      { position: 1, groups: [{ folder: null, files: [file("a", "Programa.pdf", "pdf", "2026-10-01T12:00:00Z")] }] },
      {
        position: 2,
        groups: [
          {
            folder: null,
            files: [
              file("b", "Planta baixa.pdf", "pdf", "2026-10-05T12:00:00Z"),
              file("c", "Implantação.dwg", "other", "2026-10-09T12:00:00Z"),
              file("d", "Terreno.jpg", "image", "2026-10-02T12:00:00Z"),
            ],
          },
        ],
      },
      { position: 3, groups: [] },
    ],
    updates: [],
  };

  it("sorts by date, type or name, in either direction", () => {
    const files = FILES.stages[1]!.groups[0]!.files as never[];
    const names = (key: "updated" | "type" | "name", direction: "asc" | "desc") =>
      sortFiles(files, { key, direction }).map((f: { name: string }) => f.name);
    expect(names("updated", "desc")).toEqual(["Implantação.dwg", "Planta baixa.pdf", "Terreno.jpg"]);
    expect(names("updated", "asc")).toEqual(["Terreno.jpg", "Planta baixa.pdf", "Implantação.dwg"]);
    expect(names("type", "asc")).toEqual(["Implantação.dwg", "Terreno.jpg", "Planta baixa.pdf"]);
    expect(names("type", "desc")).toEqual(["Planta baixa.pdf", "Terreno.jpg", "Implantação.dwg"]);
    expect(names("name", "asc")).toEqual(["Implantação.dwg", "Planta baixa.pdf", "Terreno.jpg"]);
    expect(names("name", "desc")).toEqual(["Terreno.jpg", "Planta baixa.pdf", "Implantação.dwg"]);
  });

  it("finds files by name or by their stage, without minding accents or case", () => {
    const stage = FILES.stages[1] as never;
    const prefs = { type: "all", sort: { key: "name", direction: "asc" }, view: "grid" } as const;
    expect(shownFiles(stage, "Levantamento", "implantacao", prefs).count).toBe(1);
    expect(shownFiles(stage, "Levantamento", "LEVANTAMENTO", prefs).count).toBe(3);
    expect(shownFiles(stage, "Levantamento", "", { ...prefs, type: "pdf" }).count).toBe(1);
    expect(shownFiles(stage, "Levantamento", "", { ...prefs, type: "dwg" }).count).toBe(1);
  });

  it("searching hides stages without a match and says how many were found", async () => {
    localStorage.clear();
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    await userEvent.type(await screen.findByLabelText("Buscar arquivos"), "baixa"); // "planta" would also find "Implantação"
    expect(screen.getByText("1 arquivo encontrado")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Levantamento" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Briefing" })).toBeNull(); // hidden
  });

  it("a stage chosen in the timeline shows even when the search hid it", async () => {
    localStorage.clear();
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    const search = await screen.findByLabelText("Buscar arquivos");
    await userEvent.type(search, "baixa");
    expect(screen.queryByRole("region", { name: "Briefing" })).toBeNull();
    Element.prototype.scrollIntoView = vi.fn();
    const timeline = screen.getByRole("list", { name: "Etapas" });
    await userEvent.click(within(timeline).getByRole("button", { name: /Briefing/ }));
    expect(screen.getByRole("region", { name: "Briefing" })).toBeVisible();
    expect(search).toHaveValue(""); // the search let go, so nothing stays hidden
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  });

  it("on a phone, never shares a file that's no longer there", async () => {
    const share = vi.fn();
    Object.assign(navigator, { canShare: () => true, share });
    const matchMedia = window.matchMedia;
    window.matchMedia = ((query: string) => ({
      media: query,
      matches: query === "(pointer: coarse)", // a touch screen
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
    })) as never;
    onTestFinished(() => {
      window.matchMedia = matchMedia;
      Object.assign(navigator, { canShare: undefined, share: undefined });
    });
    let status = 404; // removed, moved, or its address expired while the page stayed open
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
      "GET /api/pages/casa-jardim/files/d": () => ({ status, body: "não encontrado" }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Abrir Terreno.jpg" }));
    const preview = screen.getByRole("dialog", { name: "Terreno.jpg" });
    await userEvent.click(within(preview).getByRole("button", { name: "Salvar" }));
    expect(share).not.toHaveBeenCalled(); // the page's own message shows instead
    status = 200;
    await userEvent.click(within(preview).getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(share).toHaveBeenCalled());
  });

  it("sends a file as the page's address at that file", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Abrir Terreno.jpg" }));
    const preview = screen.getByRole("dialog", { name: "Terreno.jpg" });
    await userEvent.click(within(preview).getByRole("button", { name: "Enviar" }));
    const whatsapp = within(preview).getByRole("link", { name: "WhatsApp" }).getAttribute("href")!;
    // By its stage and name: a file's key expires, and Drive's ids stay off the page.
    expect(decodeURIComponent(whatsapp)).toContain(`${window.location.origin}/casa-jardim?etapa=2&arquivo=Terreno.jpg`);
  });

  it("a file's address opens its stage, at the file, with its preview open", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    at("/casa-jardim?etapa=1&arquivo=Programa.pdf", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    // "Programa.pdf" is in Briefing, not the current stage.
    const preview = await screen.findByRole("dialog", { name: "Programa.pdf" });
    expect(screen.getByRole("button", { name: "Etapa aberta: Briefing" })).toBeInTheDocument();
    await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
    await userEvent.click(within(preview).getByRole("button", { name: "Fechar" }));
    expect(window.location.search).toBe(""); // closed: reloading shows the page as usual
  });

  it("a file's address for a file no longer there shows the page as usual", async () => {
    at("/casa-jardim?etapa=2&arquivo=Programa.pdf", { // renamed, moved or removed
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    expect(await screen.findByRole("button", { name: "Abrir Terreno.jpg" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("a file's address finds it in a second subfolder of the same name", async () => {
    const other = file("e", "Corte.pdf", "pdf", "2026-10-03T12:00:00Z");
    const stages = [
      // Drive allows sibling folders with the same name.
      { position: 1, groups: [{ folder: "Revisão", files: FILES.stages[0]!.groups[0]!.files }, { folder: "Revisão", files: [other] }] },
      ...FILES.stages.slice(1),
    ];
    at("/casa-jardim?etapa=1&pasta=Revis%C3%A3o&arquivo=Corte.pdf", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: { ...FILES, stages } }),
    });
    expect(await screen.findByRole("dialog", { name: "Corte.pdf" })).toBeInTheDocument();
  });

  it("a file's address names its subfolder, so a file of the same name elsewhere isn't opened", async () => {
    const twin = file("e", "Programa.pdf", "image", "2026-10-03T12:00:00Z");
    const stages = [
      { position: 1, groups: [FILES.stages[0]!.groups[0], { folder: "Revisão", files: [twin] }] },
      ...FILES.stages.slice(1),
    ];
    at("/casa-jardim?etapa=1&pasta=Revis%C3%A3o&arquivo=Programa.pdf", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: { ...FILES, stages } }),
    });
    const preview = await screen.findByRole("dialog", { name: "Programa.pdf" });
    expect(within(preview).getByRole("img")).toHaveAttribute("src", expect.stringContaining("/files/e")); // the image one
    await userEvent.click(within(preview).getByRole("button", { name: "Enviar" }));
    const whatsapp = within(preview).getByRole("link", { name: "WhatsApp" }).getAttribute("href")!;
    expect(decodeURIComponent(whatsapp)).toContain("?etapa=1&pasta=Revis%C3%A3o&arquivo=Programa.pdf");
  });

  it("while searching, a stage whose files couldn't be read still says so", async () => {
    localStorage.clear();
    const stages = [...FILES.stages.slice(0, 2), { position: 3, groups: [], unavailable: true }];
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: { ...FILES, stages } }),
    });
    await userEvent.type(await screen.findByLabelText("Buscar arquivos"), "baixa");
    expect(screen.queryByRole("region", { name: "Briefing" })).toBeNull(); // no match: hidden
    const unread = screen.getByRole("region", { name: "Estudo Preliminar" });
    expect(within(unread).getByText(/Não foi possível carregar os arquivos/)).toBeVisible();
  });

  it("while searching, a stage with matches can still be closed", async () => {
    localStorage.clear();
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    const search = await screen.findByLabelText("Buscar arquivos");
    await userEvent.type(search, "baixa");
    await userEvent.click(screen.getByRole("button", { name: "Etapa aberta: Levantamento" }));
    expect(screen.getByRole("button", { name: "Abrir etapa Levantamento" })).toHaveAttribute("aria-expanded", "false");
    // A new search opens every match again.
    await userEvent.clear(search);
    await userEvent.type(search, "planta");
    expect(screen.getByRole("button", { name: "Etapa aberta: Levantamento" })).toBeInTheDocument();
  });

  it("an image that won't load shows the file's card, not a broken image", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Abrir Terreno.jpg" }));
    const preview = screen.getByRole("dialog", { name: "Terreno.jpg" });
    fireEvent.error(within(preview).getByRole("img", { name: "Terreno.jpg" }));
    expect(within(preview).queryByRole("img")).toBeNull();
    expect(within(preview).getByRole("link", { name: "Abrir original" })).toBeInTheDocument();
  });

  it("a stage chosen in the updates shows even when the search hid it", async () => {
    localStorage.clear();
    const news = { id: "u1", kind: "file_published", occurred_at: "2026-10-15T12:00:00Z", stage_position: 1, name: "Programa.pdf" };
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: { ...FILES, updates: [news] } }),
    });
    await userEvent.type(await screen.findByLabelText("Buscar arquivos"), "baixa");
    expect(screen.queryByRole("region", { name: "Briefing" })).toBeNull();
    Element.prototype.scrollIntoView = vi.fn();
    await userEvent.click(screen.getByLabelText("Últimas atualizações, 1 não lida"));
    const panel = screen.getByRole("region", { name: "Últimas atualizações" });
    await userEvent.click(within(panel).getByRole("button", { name: /Ver etapa/ }));
    expect(screen.getByRole("region", { name: "Briefing" })).toBeVisible();
  });

  it("orders files from one dropdown, the painel's, and keeps an order saved before directions", async () => {
    localStorage.setItem("file-prefs", JSON.stringify({ sort: "name", view: "grid" })); // saved before 22 Oct 2026
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    const order = (await screen.findByLabelText("Ordenar por")) as HTMLSelectElement;
    expect([...order.options].map((option) => option.text)).toEqual([
      "Atualização: mais recentes",
      "Atualização: mais antigas",
      "Nome: A–Z",
      "Nome: Z–A",
      "Tipo: A–Z",
      "Tipo: Z–A",
    ]);
    expect(order).toHaveValue("name-asc"); // "name", from before, is A–Z
    await userEvent.selectOptions(order, "Nome: Z–A");
    expect(JSON.parse(localStorage.getItem("file-prefs")!)).toMatchObject({ sort: "name-desc" });
  });

  it("switches to a list, and remembers it", async () => {
    localStorage.clear();
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Visualizar em lista" }));
    expect(document.querySelector(".files")).toHaveAttribute("data-view", "list");
    expect(JSON.parse(localStorage.getItem("file-prefs")!)).toMatchObject({ view: "list" });
  });

  it("opens a file's preview, with its actions", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Abrir Terreno.jpg" }));
    const preview = screen.getByRole("dialog", { name: "Terreno.jpg" });
    expect(within(preview).getByRole("img", { name: "Terreno.jpg" })).toHaveAttribute(
      "src",
      "/api/pages/casa-jardim/files/d?inline=true",
    );
    expect(within(preview).getByRole("link", { name: "Abrir original" })).toHaveAttribute(
      "href",
      "/api/pages/casa-jardim/files/d?inline=true",
    );
    await userEvent.click(within(preview).getByRole("button", { name: "Enviar" }));
    const whatsapp = within(preview).getByRole("link", { name: "WhatsApp" });
    // The page's address, not the file's (which works only for a while).
    expect(decodeURIComponent(whatsapp.getAttribute("href")!)).toContain(`${window.location.origin}/casa-jardim`);
    await userEvent.click(within(preview).getByRole("button", { name: "Fechar" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes the send menu with a click elsewhere in the preview, and the preview with a click around it", async () => {
    at("/casa-jardim", {
      "GET /api/pages/casa-jardim": () => ({ body: PAGE }),
      "GET /api/pages/casa-jardim/files": () => ({ body: FILES }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Abrir Terreno.jpg" }));
    const preview = screen.getByRole("dialog", { name: "Terreno.jpg" });
    await userEvent.click(within(preview).getByRole("button", { name: "Enviar" }));
    expect(within(preview).getByRole("link", { name: "WhatsApp" })).toBeVisible();
    await userEvent.click(within(preview).getByRole("heading", { name: "Terreno.jpg" }));
    expect(within(preview).queryByRole("link", { name: "WhatsApp" })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Terreno.jpg" })).toBeInTheDocument(); // inside: stays open
    // The dimmed page around it: the click lands on the dialog element itself.
    await userEvent.click(preview);
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
