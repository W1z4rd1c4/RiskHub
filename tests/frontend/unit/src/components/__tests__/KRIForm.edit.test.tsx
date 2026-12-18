import type * as ReactRouterDomModule from 'react-router-dom';
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { KRIFormContainer as KRIForm } from "@/components/kri-form/KRIFormContainer";

const mockNavigate = vi.fn();
const mockGetRisk = vi.hoisted(() => vi.fn());
const mockGetRisks = vi.hoisted(() => vi.fn());
const mockGetLinkedRisks = vi.hoisted(() => vi.fn());
const mockListVisibleUsers = vi.hoisted(() => vi.fn());
const mockGetVendors = vi.hoisted(() => vi.fn());
const mockUpdateKri = vi.hoisted(() => vi.fn());

vi.mock("react-router-dom", async () => {
  const actual =
    await vi.importActual<typeof ReactRouterDomModule>(
      "react-router-dom",
    );
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

vi.mock("@/services/riskApi", () => ({
  riskApi: {
    getRisks: mockGetRisks,
    getRisk: mockGetRisk,
  },
}));

vi.mock("@/services/userApi", () => ({
  userApi: {
    listVisibleUsers: mockListVisibleUsers,
  },
}));

vi.mock("@/services/vendorApi", () => ({
  vendorApi: {
    getVendors: mockGetVendors,
  },
}));

vi.mock("@/services/vendorLinkApi", () => ({
  vendorLinkApi: {
    getLinkedRisks: mockGetLinkedRisks,
  },
}));

vi.mock("@/services/kriApi", () => ({
  kriApi: {
    createKRI: vi.fn(),
    updateKRI: mockUpdateKri,
  },
}));

const initialData = {
  risk_id: 101,
  metric_name: "Claims Leakage Ratio",
  description: "Monitors operational leakage trend.",
  current_value: 12.5,
  lower_limit: 0,
  upper_limit: 10,
  unit: "%",
  frequency: "quarterly" as const,
};

function renderEditForm() {
  const router = createMemoryRouter([{
    path: "/",
    element: (
      <KRIForm
        initialData={initialData}
        initialLinkedVendorIds={[12]}
        isEdit
        kriId={21}
      />
    ),
  }]);
  render(<RouterProvider router={router} />);
}

async function advanceToDetailsAndSelectVendor() {
  await waitFor(() => {
    expect(mockGetRisk).toHaveBeenCalledWith(101);
  });

  fireEvent.click(screen.getByRole("button", { name: /Next|Další/i }));

  const vendorCheckbox = await screen.findByRole("checkbox", {
    name: /Vendor Twenty-One/i,
  });
  fireEvent.click(vendorCheckbox);
}

describe("KRIForm edit flow", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetRisks.mockResolvedValue({ items: [], total: 0, offset: 0, limit: 50 });
    mockGetRisk.mockResolvedValue({
      id: 101,
      risk_id_code: "RISK-101",
      name: "Claims Ops Risk",
      process: "Claims",
      risk_type: "operational",
      category: "Operational",
      description: "Primary claims risk.",
      gross_score: 9,
      gross_probability: 3,
      gross_impact: 3,
      net_score: 4,
      status: "active",
      is_priority: false,
      department_id: 9,
      department: { id: 9, name: "Operations" },
      owner_id: 2,
    });
    mockGetLinkedRisks.mockResolvedValue([]);
    mockListVisibleUsers.mockResolvedValue([]);
    mockGetVendors.mockResolvedValue({
      items: [
        { id: 12, name: "Vendor Twelve", status: "active" },
        { id: 21, name: "Vendor Twenty-One", status: "active" },
      ],
      total: 2,
      offset: 0,
      limit: 25,
    });
  });

  it("returns to the KRI with the pending notice when the update is queued (D12 / PM-2)", async () => {
    mockUpdateKri.mockResolvedValue({
      status: "approval_required",
      approval_id: 88,
      action_type: "edit",
      message: "KRI update submitted for approval.",
      pending_fields: ["metric_name", "description", "linked_vendor_ids"],
    });

    renderEditForm();
    await advanceToDetailsAndSelectVendor();

    fireEvent.click(
      screen.getByRole("button", { name: /Edit KRI|Upravit KRI/i }),
    );

    await waitFor(() => {
      expect(mockUpdateKri).toHaveBeenCalledWith(
        21,
        expect.objectContaining({
          metric_name: "Claims Leakage Ratio",
          description: "Monitors operational leakage trend.",
          linked_vendor_ids: [12, 21],
        }),
      );
    });

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith("/kris/21", {
        state: { approvalQueued: { approvalId: 88 } },
      });
    });
  });

  it("navigates to the KRI detail page when the update applies immediately", async () => {
    mockUpdateKri.mockResolvedValue({
      id: 21,
      metric_name: "Claims Leakage Ratio",
    });

    renderEditForm();
    await advanceToDetailsAndSelectVendor();

    fireEvent.click(
      screen.getByRole("button", { name: /Edit KRI|Upravit KRI/i }),
    );

    await waitFor(() => {
      expect(mockUpdateKri).toHaveBeenCalledWith(
        21,
        expect.objectContaining({
          linked_vendor_ids: [12, 21],
        }),
      );
    });

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith("/kris/21");
    });
  });

  it("updates and invalidates the KRI detail query cache on direct-save edit before navigating", async () => {
    const { QueryClientProvider } = await import("@tanstack/react-query");
    const { createTestQueryClient } = await import("@test/queryClient");
    const { entityDetailQueryKey, entityDetailQueryPrefix } = await import("@/lib/queryKeys/detail");
    const { getSessionSnapshot } = await import("@/services/session");

    const updatedKri = {
      id: 21,
      risk_id: 101,
      metric_name: "Updated Claims Leakage Ratio",
      description: "Monitors operational leakage trend.",
      current_value: 12.5,
      lower_limit: 0,
      upper_limit: 10,
      unit: "%",
      frequency: "quarterly",
    };
    mockUpdateKri.mockResolvedValue(updatedKri);

    const queryClient = createTestQueryClient();
    const detailKey = entityDetailQueryKey("kri", getSessionSnapshot().user?.id, 21);
    queryClient.setQueryData(detailKey, { ...updatedKri, metric_name: "Stale Name" });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const router = createMemoryRouter([{
      path: "/",
      element: (
        <QueryClientProvider client={queryClient}>
          <KRIForm
            initialData={initialData}
            initialLinkedVendorIds={[12]}
            isEdit
            kriId={21}
          />
        </QueryClientProvider>
      ),
    }]);
    render(<RouterProvider router={router} />);

    await advanceToDetailsAndSelectVendor();
    fireEvent.click(screen.getByRole("button", { name: /Edit KRI|Upravit KRI/i }));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith("/kris/21");
    });
    expect(queryClient.getQueryData(detailKey)).toEqual(updatedKri);
    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: entityDetailQueryPrefix("kri"),
      refetchType: "none",
    });
  });
});
