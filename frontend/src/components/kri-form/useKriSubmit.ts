import { QueryClientContext } from "@tanstack/react-query";
import { type FormEvent, useCallback, useContext } from "react";
import type { NavigateFunction } from "react-router-dom";

import { useApprovalQueued } from "@/hooks/useApprovalQueued";
import { parseUpdateResult } from "@/lib/approvalUi";
import { entityDetailQueryKey, entityDetailQueryPrefix } from "@/lib/queryKeys/detail";
import { useVendorContextOutcome } from "@/pages/vendors/useVendorContextOutcome";
import { ApiClientError } from "@/services/apiClient";
import { kriApi } from "@/services/kriApi";
import { logError } from "@/services/logger";
import { getSessionSnapshot } from "@/services/session";
import { vendorLinkApi } from "@/services/vendorLinkApi";
import type { KeyRiskIndicator, KRICreate } from "@/types/kri";
import { isProcessApprovalQueuedResponse } from "@/types/process";

import { validateKriCreatePrerequisites } from "./kriForm.utils";
import type { KRIFormVendorContext } from "./kriForm.types";
import type { KriFormStatePatch } from "./useKriFormState";

type TranslateFn = (key: string, options?: Record<string, unknown>) => string;

interface UseKriSubmitArgs {
  acceptCurrentSnapshot: (snapshot?: string) => void;
  effectiveVendorIds: number[];
  formData: Partial<KRICreate>;
  isEdit: boolean;
  isSubmitting: boolean;
  isSelectedRiskLinkedToVendor: boolean;
  kriId?: number;
  navigate: NavigateFunction;
  onSuccess?: (kriId: number) => void | Promise<void>;
  setStatePatch: (patch: KriFormStatePatch) => void;
  submittedSnapshot: string;
  t: TranslateFn;
  validateStep1: () => boolean;
  validateStep2: () => boolean;
  vendorContext: KRIFormVendorContext | null;
}

interface KriCreateOptions {
  linkRiskFirst?: boolean;
  requestReason?: string;
}

interface ParentRiskLinkApproval { approvalId: number; returnTo: string }

async function submitProtectedParentRiskLink(
  vendorContext: KRIFormVendorContext | null,
  riskId: number | null | undefined,
  options: KriCreateOptions,
): Promise<ParentRiskLinkApproval | null> {
  if (!vendorContext?.protectedChangeRequiresApproval || !options.linkRiskFirst || !riskId) {
    return null;
  }

  const result = await vendorLinkApi.linkRisk(vendorContext.vendorId, riskId, options.requestReason);
  if (isProcessApprovalQueuedResponse(result)) {
    return { approvalId: result.approval_id, returnTo: vendorContext.returnTo };
  }
  return null;
}

export function useKriSubmit({
  acceptCurrentSnapshot,
  effectiveVendorIds,
  formData,
  isEdit,
  isSubmitting,
  isSelectedRiskLinkedToVendor,
  kriId,
  navigate,
  onSuccess,
  setStatePatch,
  submittedSnapshot,
  t,
  validateStep1,
  validateStep2,
  vendorContext,
}: UseKriSubmitArgs) {
  const isProtectedVendorContext = Boolean(vendorContext?.protectedChangeRequiresApproval);
  const queryClient = useContext(QueryClientContext);
  // D12 / PM-2: approval-routed outcomes return to the entity page with the
  // pending notice + toast; D9: vendor-context outcomes are toasts.
  const announceApprovalQueued = useApprovalQueued();
  const reportVendorOutcome = useVendorContextOutcome();

  const finalizeCreate = useCallback(
    async (options: KriCreateOptions = {}) => {
      if (!validateKriCreatePrerequisites(validateStep1, validateStep2, vendorContext, setStatePatch)) return;

      // A protected Vendor must not be linked through the direct create
      // payload — the relationship goes through the governed
      // vendor.link.kri.add route after the KRI exists (#100).
      let completionPatch: KriFormStatePatch = {};
      try {
        setStatePatch({ error: null, isSubmitting: true });
        const parentRiskApproval = await submitProtectedParentRiskLink(vendorContext, formData.risk_id, options);
        if (parentRiskApproval !== null) {
          completionPatch = { pendingGovernedCreate: null };
          acceptCurrentSnapshot(submittedSnapshot);
          announceApprovalQueued({ approvalId: parentRiskApproval.approvalId, to: parentRiskApproval.returnTo });
          return;
        }
        const newKRI = await kriApi.createKRI({
          ...(formData as KRICreate),
          linked_vendor_ids:
            vendorContext && isProtectedVendorContext
              ? effectiveVendorIds.filter((vendorId) => vendorId !== vendorContext.vendorId)
              : effectiveVendorIds,
          ensure_parent_risk_vendor_ids:
            vendorContext && options.linkRiskFirst && !isProtectedVendorContext
              ? [vendorContext.vendorId]
              : undefined,
        });
        completionPatch = { pendingGovernedCreate: null };
        if (vendorContext) {
          let linkedDirectly = true;
          if (isProtectedVendorContext) {
            try {
              const result = await vendorLinkApi.linkKRI(vendorContext.vendorId, newKRI.id, options.requestReason);
              if (isProcessApprovalQueuedResponse(result)) {
                acceptCurrentSnapshot(submittedSnapshot);
                announceApprovalQueued({ approvalId: result.approval_id, to: vendorContext.returnTo });
                return;
              }
            } catch (error) {
              logError("KRI created but failed to link vendor context.", error);
              linkedDirectly = false;
            }
          }
          acceptCurrentSnapshot(submittedSnapshot);
          reportVendorOutcome({
            tone: linkedDirectly ? "success" : "warn",
            message: linkedDirectly ? t("vendors:links.kris.created_and_linked") : t("vendors:links.kris.created_but_not_linked"),
            ctaHref: `/kris/${newKRI.id}`,
            ctaLabel: t("vendors:links.actions.open_kri"),
          });
          void navigate(vendorContext.returnTo);
          return;
        }

        acceptCurrentSnapshot(submittedSnapshot);
        if (onSuccess) return onSuccess(newKRI.id);

        void navigate(`/kris/${newKRI.id}`);
      } catch (error: unknown) {
        if (error instanceof ApiClientError) {
          setStatePatch({ error: error.rawMessage ?? error.messageKey });
        } else {
          setStatePatch({ error: "errorKeys.save_kri_failed" });
        }
      } finally {
        setStatePatch({ isMismatchDialogOpen: false, isSubmitting: false, ...completionPatch });
      }
    },
    [
      effectiveVendorIds, acceptCurrentSnapshot, announceApprovalQueued, formData,
      isProtectedVendorContext, navigate, onSuccess, reportVendorOutcome,
      setStatePatch, submittedSnapshot, t, validateStep1, validateStep2, vendorContext,
    ],
  );

  const beginCreate = useCallback(
    async (options: KriCreateOptions = {}) => {
      if (isProtectedVendorContext) {
        setStatePatch({ isMismatchDialogOpen: false, pendingGovernedCreate: options });
        return;
      }
      await finalizeCreate(options);
    },
    [finalizeCreate, isProtectedVendorContext, setStatePatch],
  );

  const handleSubmit = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();

      if (isSubmitting) return;

      if (!validateStep1() || !validateStep2()) return;

      if (!isEdit) {
        if (vendorContext && formData.risk_id && !isSelectedRiskLinkedToVendor) {
          setStatePatch({ isMismatchDialogOpen: true });
          return;
        }
        await beginCreate();
        return;
      }

      try {
        setStatePatch({ error: null, isSubmitting: true });

        if (kriId) {
          const { current_value: _currentValue, ...updatePayload } = formData;
          const result = await kriApi.updateKRI(kriId, {
            ...updatePayload,
            linked_vendor_ids: effectiveVendorIds,
          });
          const parsed = parseUpdateResult(result);
          if (parsed.kind === "approval") {
            acceptCurrentSnapshot(submittedSnapshot);
            setStatePatch({ isSubmitting: false });
            announceApprovalQueued({ approvalId: parsed.approvalId, to: `/kris/${kriId}` });
            return;
          }
          if (queryClient) {
            queryClient.setQueryData(
              entityDetailQueryKey("kri", getSessionSnapshot().user?.id, kriId),
              result as KeyRiskIndicator,
            );
            void queryClient.invalidateQueries({
              queryKey: entityDetailQueryPrefix("kri"),
              refetchType: "none",
            });
          }
          acceptCurrentSnapshot(submittedSnapshot);
          void navigate(`/kris/${kriId}`);
        }
      } catch (error: unknown) {
        if (error instanceof ApiClientError) {
          setStatePatch({ error: error.rawMessage ?? error.messageKey });
        } else {
          setStatePatch({ error: "errorKeys.save_kri_failed" });
        }
      } finally {
        setStatePatch({ isSubmitting: false });
      }
    },
    [
      effectiveVendorIds, acceptCurrentSnapshot, announceApprovalQueued, beginCreate,
      formData, isEdit, isSubmitting, isSelectedRiskLinkedToVendor, kriId,
      navigate, queryClient, setStatePatch, submittedSnapshot, validateStep1,
      validateStep2, vendorContext,
    ],
  );

  return {
    beginCreate,
    finalizeCreate,
    handleSubmit,
  };
}
