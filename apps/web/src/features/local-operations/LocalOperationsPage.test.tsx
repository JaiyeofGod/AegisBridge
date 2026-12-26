import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { LocalOperationsPage, LocalWorkflowAction } from "./LocalOperationsPage";

const mocks = vi.hoisted(() => ({
  user: { data_origin: "operator", roles: ["Administrator"], permissions: ["asset.read", "user.role.manage", "administration.manage"] },
  get: vi.fn(),
  mutate: vi.fn(),
}));
vi.mock("@/features/data-origin", () => ({ localLive: true }));
vi.mock("@/features/auth/useAuthSession", () => ({ useAuthStatus: () => ({user: mocks.user}) }));
vi.mock("@/components/navigation/AppShell", () => ({AppShell: ({children}: {children: React.ReactNode}) => <main>{children}</main>}));
vi.mock("@/services/api-client", () => ({apiGet: mocks.get, apiMutate: mocks.mutate}));

function renderWorkflows(node = <LocalOperationsPage />) {
  return render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}>{node}</QueryClientProvider>);
}

describe("local workflows", () => {
  beforeEach(() => {
    mocks.user = {data_origin:"operator", roles:["Administrator"], permissions:["asset.read","user.role.manage","administration.manage"]};
    mocks.get.mockReset().mockResolvedValue([]);
    mocks.mutate.mockReset().mockResolvedValue({status:"granted"});
  });
  it("shows approved operations and performs an explicit grant with CSRF client", async () => {
    renderWorkflows();
    fireEvent.click(screen.getByRole("button", {name:"Access governance"}));
    const form = screen.getByRole("form", {name:"Grant approved role"});
    fireEvent.change(within(form).getByLabelText("Approved request ID"), {target:{value:"ARQ-EXAMPLE"}});
    fireEvent.change(within(form).getByLabelText("Grant justification"), {target:{value:"Verified approval"}});
    fireEvent.submit(form);
    expect(await screen.findByText("Operation completed.")).toBeInTheDocument();
    expect(mocks.mutate).toHaveBeenCalledWith("POST","/api/v1/local/workflows/access/requests/ARQ-EXAMPLE/grant",{note:"Verified approval"});
  });
  it("hides privileged actions from a reader", () => {
    mocks.user.roles = ["Read Only"];
    mocks.user.permissions = ["asset.read"];
    renderWorkflows();
    expect(screen.queryByRole("form",{name:"Import authorized sensor metadata"})).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button",{name:"Access governance"}));
    expect(screen.queryByRole("form",{name:"Grant approved role"})).not.toBeInTheDocument();
    expect(screen.getByRole("form",{name:"Request role"})).toBeInTheDocument();
  });
  it("exposes vendor review to risk roles but not grant-only users", async () => {
    mocks.user.permissions = ["risk.read", "risk.manage"];
    renderWorkflows();
    fireEvent.click(screen.getByRole("button", {name:"Vendor risk"}));
    const form = screen.getByRole("form", {name:"Create vendor"});
    fireEvent.change(within(form).getByLabelText("Vendor name"), {target:{value:"Example vendor"}});
    fireEvent.change(within(form).getByLabelText("Service name"), {target:{value:"Example service"}});
    fireEvent.change(within(form).getByLabelText("Service description"), {target:{value:"Local review"}});
    fireEvent.submit(form);
    expect(await screen.findByText("Operation completed.")).toBeInTheDocument();
    expect(mocks.mutate).toHaveBeenCalledWith("POST","/api/v1/local/workflows/vendors",
      {name:"Example vendor",service:"Example service",description:"Local review"});
  });
  it("creates a risk directly from the module dialog", async () => {
    mocks.user.permissions = ["risk.manage"];
    renderWorkflows(<LocalWorkflowAction label="Create risk" workflow="Create risk" />);
    fireEvent.click(screen.getByRole("button", {name:"Create risk"}));
    const form = screen.getByRole("form", {name:"Create risk"});
    fireEvent.change(within(form).getByLabelText("Title"), {target:{value:"Test risk"}});
    fireEvent.change(within(form).getByLabelText("Risk statement"), {target:{value:"Local test"}});
    fireEvent.change(within(form).getByLabelText(/Likelihood/), {target:{value:"1"}});
    fireEvent.change(within(form).getByLabelText(/Impact/), {target:{value:"2"}});
    fireEvent.submit(form);
    expect(await screen.findByText("Operation completed.")).toBeInTheDocument();
    expect(mocks.mutate).toHaveBeenCalledWith("POST","/api/v1/local/workflows/risks",
      {title:"Test risk", statement:"Local test", likelihood:1, impact:2});
  });
  it("blocks non-operator data origins", () => {
    mocks.user.data_origin = "simulated";
    renderWorkflows();
    expect(screen.getByText("These workflows are not available in Demo.")).toBeInTheDocument();
    expect(mocks.get).not.toHaveBeenCalled();
    expect(mocks.mutate).not.toHaveBeenCalled();
  });
});

