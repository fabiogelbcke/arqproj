import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fakeApi, ME, renderAt, TENANT } from "../test/render";
import type { ProposalRow } from "./proposals";

afterEach(() => vi.unstubAllGlobals());

function row(changes: Partial<ProposalRow>): ProposalRow {
  return {
    project_id: "p-1",
    name: "Casa do Lago",
    client_name: "Família Souza",
    slug: "casa-do-lago",
    state: "open",
    version: 2,
    saved_at: "2026-10-28T15:00:00Z",
    fee: 2_900_000,
    created_at: "2026-10-27T12:00:00Z",
    row_version: 4,
    archived: false,
    ...changes,
  };
}

const ROWS = [
  row({}),
  row({ project_id: "p-2", name: "Casa Nova", slug: "casa-nova", version: null, saved_at: null, fee: null }),
  row({ project_id: "p-3", name: "Casa Jardim", slug: "casa-jardim", state: "accepted" }),
  row({ project_id: "p-4", name: "Casa Velha", slug: "casa-velha", state: "declined" }),
];

function api(extra = {}) {
  return fakeApi({
    "GET /api/tenant": () => ({ body: TENANT }),
    "GET /api/me": () => ({ body: ME }),
    "GET /api/proposals": () => ({ body: ROWS }),
    "GET /api/onboarding": () => ({ body: { storage_connected: true, office_details: true, has_project: true } }),
    ...extra,
  });
}

describe("the Propostas tab (A42)", () => {
  it("is a tab beside Projetos", async () => {
    api({ "GET /api/projects": () => ({ body: [] }) });
    renderAt("/");
    const nav = await screen.findByRole("navigation", { name: "Painel" });
    expect(await within(nav).findByRole("link", { name: "Propostas" })).toHaveAttribute("href", "/propostas");
  });

  it("lists open, accepted and declined proposals, each opening where it should", async () => {
    api();
    renderAt("/propostas");
    const open = await screen.findByRole("region", { name: /Ativas/ });
    // Saved: its page, as the client sees it. Never saved: the generator, to write it.
    expect(within(open).getByRole("link", { name: /Casa do Lago/ })).toHaveAttribute("href", "/casa-do-lago");
    expect(within(open).getByRole("link", { name: /Casa Nova/ })).toHaveAttribute("href", "/projetos/p-2/proposta");
    expect(within(open).getByText("Ainda não salva")).toBeInTheDocument();
    expect(within(open).getAllByText("R$ 29.000,00").length).toBe(1);
    expect(within(screen.getByRole("region", { name: /Aceitas/ })).getByRole("link", { name: /Casa Jardim/ })).toHaveAttribute(
      "href",
      "/casa-jardim",
    );
    expect(within(screen.getByRole("region", { name: /Recusadas/ })).getByText("Casa Velha")).toBeInTheDocument();
  });

  it("totals each group's amounts beside its name", async () => {
    api();
    renderAt("/propostas");
    const open = await screen.findByRole("region", { name: /Ativas/ });
    expect(within(open).getByText("R$ 29.000,00 em aberto")).toBeInTheDocument(); // the unsaved one adds nothing
    expect(within(screen.getByRole("region", { name: /Aceitas/ })).getByText("R$ 29.000,00 aceitos")).toBeInTheDocument();
  });

  it("finds a proposal by its name or client, and says when none matches", async () => {
    api();
    renderAt("/propostas");
    const search = await screen.findByRole("searchbox", { name: "Buscar propostas" });
    await userEvent.type(search, "souza jardim");
    expect(screen.getByRole("link", { name: /Casa Jardim/ })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Casa do Lago/ })).toBeNull();
    expect(screen.queryByRole("region", { name: /Ativas/ })).toBeNull(); // emptied by the search: left out
    await userEvent.clear(search);
    await userEvent.type(search, "inexistente");
    expect(screen.getByText("Nenhuma proposta encontrada para “inexistente”.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Limpar busca" }));
    expect(await screen.findByRole("link", { name: /Casa do Lago/ })).toBeInTheDocument();
  });

  it("says what a proposal is while the office has none", async () => {
    api({ "GET /api/proposals": () => ({ body: [] }) });
    renderAt("/propostas");
    expect(await screen.findByText(/Quando ela for aceita, vira um projeto/)).toBeInTheDocument();
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(screen.getByRole("button", { name: "Nova proposta" })).toBeInTheDocument();
  });

  it("starts a new proposal from here", async () => {
    api({ "GET /api/drive": () => ({ body: { kind: "folder", writer_status: "none", reader_status: "unknown" } }) });
    renderAt("/propostas");
    await userEvent.click(await screen.findByRole("button", { name: "Nova proposta" }));
    expect(await screen.findByRole("dialog", { name: "Nova proposta" })).toBeInTheDocument();
  });

  it("marks one declined from its menu, and reopens a declined one", async () => {
    const sent = api({ "PATCH /api/projects/p-1": () => ({ body: {} }), "PATCH /api/projects/p-4": () => ({ body: {} }) });
    renderAt("/propostas");
    await userEvent.click(await screen.findByRole("button", { name: "Ações de Casa do Lago" }));
    await userEvent.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "Marcar como recusada" }));
    await waitFor(() => expect(sent.some((r) => r.path === "/api/projects/p-1")).toBe(true));
    expect(sent.find((r) => r.path === "/api/projects/p-1")!.body).toEqual({ status: "archived", row_version: 4 });

    await userEvent.click(screen.getByRole("button", { name: "Ações de Casa Velha" }));
    await userEvent.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "Reabrir proposta" }));
    await waitFor(() => expect(sent.some((r) => r.path === "/api/projects/p-4")).toBe(true));
    expect(sent.find((r) => r.path === "/api/projects/p-4")!.body).toEqual({ status: "proposal", row_version: 4 });
  });

  it("archives any proposal from its menu, with a way to undo it", async () => {
    const sent = api({
      "PUT /api/projects/p-1/proposal-archived": () => ({ status: 204 }),
      "PUT /api/projects/p-3/proposal-archived": () => ({ status: 204 }),
    });
    renderAt("/propostas");
    await userEvent.click(await screen.findByRole("button", { name: "Ações de Casa do Lago" }));
    await userEvent.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "Arquivar" }));
    await waitFor(() => expect(sent.some((r) => r.path === "/api/projects/p-1/proposal-archived")).toBe(true));
    expect(sent.find((r) => r.path === "/api/projects/p-1/proposal-archived")!.body).toEqual({ archived: true });
    // Open (or declined): the client's link goes offline, and the toast says so.
    expect(
      await screen.findByText("“Casa do Lago” arquivada. O link do cliente fica fora do ar até você desarquivar."),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Desfazer" }));
    await waitFor(() =>
      expect(sent.filter((r) => r.path === "/api/projects/p-1/proposal-archived").map((r) => r.body)).toEqual([
        { archived: true },
        { archived: false },
      ]),
    );
    // An accepted one too: its row only, the project's page stays.
    await userEvent.click(screen.getByRole("button", { name: "Ações de Casa Jardim" }));
    await userEvent.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "Arquivar" }));
    expect(await screen.findByText("“Casa Jardim” arquivada.")).toBeInTheDocument();
  });

  it("keeps archived ones under a closed Arquivadas, each saying how it ended, to unarchive", async () => {
    const archivedRows = [
      ...ROWS.slice(0, 3),
      row({ project_id: "p-4", name: "Casa Velha", slug: "casa-velha", state: "declined", archived: true }),
      row({ project_id: "p-5", name: "Casa Antiga", slug: "casa-antiga", state: "accepted", archived: true }),
    ];
    const sent = api({
      "GET /api/proposals": () => ({ body: archivedRows }),
      "PUT /api/projects/p-4/proposal-archived": () => ({ status: 204 }),
    });
    renderAt("/propostas");
    await screen.findByRole("region", { name: /Ativas/ });
    expect(screen.queryByRole("region", { name: /Recusadas/ })).toBeNull(); // its only one is archived
    expect(screen.queryByText("Casa Velha")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Arquivadas (2)" }));
    const archived = screen.getByRole("region", { name: "Arquivadas (2)" });
    expect(within(archived).getByRole("link", { name: /Casa Velha/ })).toHaveTextContent("Recusada");
    expect(within(archived).getByRole("link", { name: /Casa Antiga/ })).toHaveTextContent("Aceita");
    await userEvent.click(within(archived).getByRole("button", { name: "Ações de Casa Velha" }));
    const menu = within(await screen.findByRole("menu"));
    expect(menu.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Desarquivar"]);
    await userEvent.click(menu.getByRole("menuitem", { name: "Desarquivar" }));
    await waitFor(() =>
      expect(sent.find((r) => r.path === "/api/projects/p-4/proposal-archived")?.body).toEqual({ archived: false }),
    );
  });

  it("opens Arquivadas while a search finds some there", async () => {
    api({
      "GET /api/proposals": () => ({
        body: [row({}), row({ project_id: "p-4", name: "Casa Velha", slug: "casa-velha", archived: true })],
      }),
    });
    renderAt("/propostas");
    await userEvent.type(await screen.findByRole("searchbox", { name: "Buscar propostas" }), "velha");
    expect(screen.getByRole("button", { name: "Arquivadas (1)" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("link", { name: /Casa Velha/ })).toBeInTheDocument();
  });
});
