import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AppShell } from "@/components/navigation/AppShell";
import { installApiFetch } from "@/test/api-fixtures";
import { renderWithProviders } from "@/test/render";

describe("local header tools", () => {
  it("searches accessible local records and provides navigable results", async () => {
    installApiFetch(undefined, { authenticated: true });
    const user = userEvent.setup();
    await renderWithProviders(<AppShell><p>Workspace</p></AppShell>);
    const search = screen.getByRole("searchbox", { name: "Search local records" });
    await waitFor(() => expect(search).toBeEnabled());
    await user.type(search, "FIN-APP-01{Enter}");
    const result = await screen.findByRole("link", {name: /AST-000/});
    expect(result.getAttribute("href")).toMatch(/^\/assets\//);
  });

  it("opens the real overview security highlights", async () => {
    installApiFetch(undefined, { authenticated: true });
    const user = userEvent.setup();
    await renderWithProviders(<AppShell><p>Workspace</p></AppShell>);
    await user.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("Seeded exposure")).toBeInTheDocument();
  });
});
