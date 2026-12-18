import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { CheckCircle2, AlertCircle, AlertTriangle, Loader2, ArrowRight, RefreshCw } from 'lucide-react';
import {
  CorrelationProposal,
  HitlApproval,
  CardSequenceApproval,
  CorrelationCandidate,
  HitlItem,
  CardMembershipInfo,
  CardRegion,
} from '../../types/hitl';
import { RapidQueueCard } from './RapidQueueCard';
import { CandidateDrawer } from './CandidateDrawer';
import { MultiCardInspectionModal } from './MultiCardInspectionModal';
import { MultiRecipeSplitModal } from './MultiRecipeSplitModal';
import { Button } from '../common/Button';
import { useKeyboard } from '../../hooks/useKeyboard';
import { api } from '../../utils/api';

function stripCardsFromApproval(
  approval: HitlApproval,
  removedIds: Set<string>
): HitlApproval | null {
  const cards = (approval.ordered_card_ids || approval.card_ids || []).filter(
    (id) => !removedIds.has(id)
  );
  if (cards.length === 0) return null;
  return {
    ...approval,
    ordered_card_ids: cards,
    card_ids: cards,
    front_card_id: cards[0],
    back_card_id: cards[1] || null,
    is_standalone: cards.length <= 1,
  };
}

export interface HitlWorkspaceProps {
  sessionId: string;
  onApprovalsCompleted: () => void;
  initialBudgetItem?: HitlItem | null;
}

export const HitlWorkspace: React.FC<HitlWorkspaceProps> = ({
  sessionId,
  onApprovalsCompleted,
  initialBudgetItem,
}) => {
  const [budgetItem, setBudgetItem] = useState<HitlItem | null>(() => initialBudgetItem || null);
  const [initialProposals, setInitialProposals] = useState<CorrelationProposal[]>([]);
  const [proposals, setProposals] = useState<CorrelationProposal[]>([]);
  const [currentIndex, setCurrentIndex] = useState<number>(0);
  const [approvals, setApprovals] = useState<HitlApproval[]>([]);
  const [rejectedCardIds, setRejectedCardIds] = useState<string[]>([]);
  const [multiCardGroups, setMultiCardGroups] = useState<Record<string, string[]>>({}); // proposal_id -> string[]

  const [isDrawerOpen, setIsDrawerOpen] = useState<boolean>(false);
  const [isInspectionModalOpen, setIsInspectionModalOpen] = useState<boolean>(false);
  const [isSplitModalOpen, setIsSplitModalOpen] = useState<boolean>(false);
  const [candidates, setCandidates] = useState<CorrelationCandidate[]>([]);
  const [loadingCandidates, setLoadingCandidates] = useState<boolean>(false);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // 1. Fetch pending HITL proposals
  const fetchProposals = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await api.getHitlPending(sessionId);
      const rawProposals = res.proposals || res.proposed_pairs || [];
      const rawItems: HitlItem[] = (res as any).items || [];
      const foundBudgetItem = rawItems.find((it) => it.kind === 'budget' || it.item_type === 'BUDGET');
      if (foundBudgetItem) {
        setBudgetItem(foundBudgetItem);
      }
      const normalizedProposals: CorrelationProposal[] = rawProposals.map((p) => {
        let orderedIds: string[] = [];
        if (p.ordered_card_ids && p.ordered_card_ids.length > 0) {
          orderedIds = [...p.ordered_card_ids];
        } else if (p.card_ids && p.card_ids.length > 0) {
          orderedIds = [...p.card_ids];
        } else {
          orderedIds = [
            p.front_card_id,
            ...(p.back_card_id ? [p.back_card_id] : []),
          ].filter(Boolean) as string[];
        }
        return {
          ...p,
          ordered_card_ids: orderedIds,
        };
      });

      setInitialProposals(normalizedProposals);
      setProposals(normalizedProposals);
      setCurrentIndex(0);
      setApprovals([]);
      setRejectedCardIds([]);

      // Initialize multi-card groups
      const initialGroups: Record<string, string[]> = {};
      normalizedProposals.forEach((p) => {
        initialGroups[p.proposal_id] = p.ordered_card_ids;
      });
      setMultiCardGroups(initialGroups);
    } catch (err: any) {
      setError(err.message || 'Failed to load correlation proposals for review');
    } finally {
      setIsLoading(false);
    }
  }, [sessionId]);

  useEffect(() => {
    if (sessionId) {
      fetchProposals();
    }
  }, [sessionId, fetchProposals]);

  const currentProposal = proposals[currentIndex] || null;
  const currentGroup = currentProposal
    ? multiCardGroups[currentProposal.proposal_id] || currentProposal.ordered_card_ids || []
    : [];

  // Derive card membership map across proposals, approvals, and rejections
  const cardMembershipMap = useMemo<Record<string, CardMembershipInfo>>(() => {
    const map: Record<string, CardMembershipInfo> = {};

    proposals.forEach((p, idx) => {
      const group = multiCardGroups[p.proposal_id] || p.ordered_card_ids || [];
      const isCurrent = currentProposal?.proposal_id === p.proposal_id;
      group.forEach((cid) => {
        map[cid] = {
          proposalId: p.proposal_id,
          proposalIndex: idx + 1,
          groupSize: group.length,
          status: group.length >= 2 ? 'grouped' : 'unpaired',
          isCurrentGroup: isCurrent,
        };
      });
    });

    approvals.forEach((a) => {
      if (a.is_rejected) return;
      const cards = a.ordered_card_ids || a.card_ids || [];
      cards.forEach((cid) => {
        const existing = map[cid];
        map[cid] = {
          proposalId: a.proposal_id ?? existing?.proposalId ?? null,
          proposalIndex: existing?.proposalIndex,
          groupSize: cards.length,
          status: 'approved',
          isCurrentGroup: currentProposal?.proposal_id === a.proposal_id,
        };
      });
    });

    rejectedCardIds.forEach((cid) => {
      const existing = map[cid];
      map[cid] = {
        proposalId: existing?.proposalId ?? null,
        proposalIndex: existing?.proposalIndex,
        groupSize: existing?.groupSize ?? 1,
        status: 'rejected',
        isCurrentGroup: false,
      };
    });

    return map;
  }, [proposals, multiCardGroups, approvals, rejectedCardIds, currentProposal]);

  const remainingLikelyRejectCount = useMemo(
    () => proposals.slice(currentIndex).filter((p) => p.recommended_action === 'LIKELY_REJECT').length,
    [proposals, currentIndex]
  );

  const deduplicateApprovals = useCallback(
    (prevApprovals: HitlApproval[], targetApproval: HitlApproval): HitlApproval[] => {
      const claimed = new Set(targetApproval.ordered_card_ids);
      const targetRegionIds = new Set(
        (targetApproval.regions || []).map((r) => r.region_id)
      );

      const cleaned = prevApprovals
        .filter((a) => a.proposal_id !== targetApproval.proposal_id)
        .map((a) => {
          const existingRegionIds = (a.regions || []).map((r) => r.region_id);
          if (targetRegionIds.size > 0 && existingRegionIds.length > 0) {
            const hasSameRegion = existingRegionIds.some((rid) =>
              targetRegionIds.has(rid)
            );
            if (!hasSameRegion) {
              return a;
            }
          }
          return stripCardsFromApproval(a, claimed);
        })
        .filter((a): a is HitlApproval => a !== null);

      return [...cleaned, targetApproval];
    },
    []
  );

  // 2. Fetch candidate drawer cards when drawer opened
  const fetchCandidates = useCallback(async (cardId: string) => {
    setLoadingCandidates(true);
    try {
      const res = await api.getHitlCandidates(cardId, sessionId);
      setCandidates(res.candidates || []);
    } catch (err: any) {
      setCandidates([]);
    } finally {
      setLoadingCandidates(false);
    }
  }, [sessionId]);

  const handleToggleDrawer = useCallback(() => {
    if (!currentProposal) return;
    if (!isDrawerOpen) {
      const primaryCardId = currentGroup[0] || (currentProposal.ordered_card_ids && currentProposal.ordered_card_ids[0]) || '';
      fetchCandidates(primaryCardId);
    }
    setIsDrawerOpen((prev) => !prev);
  }, [currentProposal, currentGroup, isDrawerOpen, fetchCandidates]);

  // Advance queue helper
  const advanceQueue = useCallback(() => {
    setIsDrawerOpen(false);
    if (currentIndex + 1 < proposals.length) {
      setCurrentIndex((prev) => prev + 1);
    } else {
      // Reached the end of queue
      setCurrentIndex(proposals.length);
    }
  }, [currentIndex, proposals.length]);

  // Actions
  const handleApprove = useCallback(() => {
    if (!currentProposal) return;
    const group = multiCardGroups[currentProposal.proposal_id] || currentProposal.ordered_card_ids || [];

    const approval: CardSequenceApproval = {
      proposal_id: currentProposal.proposal_id,
      ordered_card_ids: group,
      front_card_id: group[0],
      back_card_id: group[1] || null,
      card_ids: group,
      is_standalone: group.length === 1 || currentProposal.is_standalone,
      is_rejected: false,
      ...(currentProposal.regions && currentProposal.regions.length > 0
        ? { regions: currentProposal.regions }
        : {}),
    };

    setApprovals((prev) => deduplicateApprovals(prev, approval));
    advanceQueue();
  }, [currentProposal, multiCardGroups, advanceQueue, deduplicateApprovals]);

  const handleStandalone = useCallback(() => {
    if (!currentProposal) return;
    const group = multiCardGroups[currentProposal.proposal_id] || currentProposal.ordered_card_ids || [];
    const standaloneId = group[0] || (currentProposal.ordered_card_ids && currentProposal.ordered_card_ids[0]) || '';
    const approval: CardSequenceApproval = {
      proposal_id: currentProposal.proposal_id,
      ordered_card_ids: [standaloneId],
      front_card_id: standaloneId,
      back_card_id: null,
      card_ids: [standaloneId],
      is_standalone: true,
      is_rejected: false,
      ...(currentProposal.regions && currentProposal.regions.length > 0
        ? { regions: currentProposal.regions }
        : {}),
    };

    setApprovals((prev) => deduplicateApprovals(prev, approval));
    advanceQueue();
  }, [currentProposal, multiCardGroups, advanceQueue, deduplicateApprovals]);

  const handleReverse = useCallback(() => {
    if (!currentProposal) return;
    const group = multiCardGroups[currentProposal.proposal_id] || currentProposal.ordered_card_ids || [];
    if (group.length <= 1) return;
    const reversedGroup = [...group].reverse();

    setProposals((prev) => {
      const copy = [...prev];
      copy[currentIndex] = {
        ...copy[currentIndex],
        ordered_card_ids: reversedGroup,
        front_card_id: reversedGroup[0],
        back_card_id: reversedGroup[1] || null,
      };
      return copy;
    });

    setMultiCardGroups((prev) => ({
      ...prev,
      [currentProposal.proposal_id]: reversedGroup,
    }));
  }, [currentProposal, currentIndex, multiCardGroups]);

  const handleReject = useCallback(() => {
    if (!currentProposal) return;
    const group = multiCardGroups[currentProposal.proposal_id] || currentProposal.ordered_card_ids || [];
    const isRegionSplit = Boolean(currentProposal.regions && currentProposal.regions.length > 0);
    const cardsToReject = isRegionSplit
      ? group.filter((cid) => {
          const usedByOtherProposal = proposals.some(
            (p, idx) =>
              idx !== currentIndex &&
              (multiCardGroups[p.proposal_id] || p.ordered_card_ids || []).includes(cid)
          );
          const usedByApproval = approvals.some(
            (a) => !a.is_rejected && (a.ordered_card_ids || a.card_ids || []).includes(cid)
          );
          return !usedByOtherProposal && !usedByApproval;
        })
      : group;
    if (cardsToReject.length > 0) {
      setRejectedCardIds((prev) => Array.from(new Set([...prev, ...cardsToReject])));
    }
    advanceQueue();
  }, [currentProposal, currentIndex, proposals, multiCardGroups, approvals, advanceQueue]);

  const handleCreateSplitProposals = useCallback(
    (regions: CardRegion[]) => {
      if (!currentProposal || regions.length < 2) return;
      const frontCardId =
        currentGroup[0] ||
        currentProposal.ordered_card_ids?.[0] ||
        currentProposal.front_card_id ||
        '';
      if (!frontCardId) return;

      const existingIds = new Set(proposals.map((p) => p.proposal_id));
      existingIds.delete(currentProposal.proposal_id);

      const splitProposals: CorrelationProposal[] = regions.map((region, idx) => {
        let candidateId = `${currentProposal.proposal_id}__split_${idx + 1}`;
        let counter = idx + 1;
        while (existingIds.has(candidateId)) {
          counter += 1;
          candidateId = `${currentProposal.proposal_id}__split_${counter}`;
        }
        existingIds.add(candidateId);

        return {
          ...currentProposal,
          proposal_id: candidateId,
          ordered_card_ids: [frontCardId],
          front_card_id: frontCardId,
          back_card_id: null,
          card_ids: [frontCardId],
          is_standalone: true,
          recommended_action: 'STANDALONE',
          contains_multiple_recipes: false,
          recipe_count_estimate: 1,
          visible_titles: region.label ? [region.label] : [],
          regions: [
            {
              ...region,
              parent_card_id: region.parent_card_id || frontCardId,
            },
          ],
          continuity_explanation: region.label
            ? `Split region "${region.label}" from ${frontCardId}`
            : `Split region ${idx + 1} from ${frontCardId}`,
        };
      });

      setProposals((prev) => [
        ...prev.slice(0, currentIndex),
        ...splitProposals,
        ...prev.slice(currentIndex + 1),
      ]);

      setMultiCardGroups((prev) => {
        const next = { ...prev };
        delete next[currentProposal.proposal_id];
        splitProposals.forEach((sp) => {
          next[sp.proposal_id] = sp.ordered_card_ids;
        });
        return next;
      });

      setIsSplitModalOpen(false);
    },
    [currentProposal, currentGroup, currentIndex, proposals]
  );

  const handleBulkRejectLikelyNonRecipe = useCallback(() => {
    const toReject = proposals
      .slice(currentIndex)
      .filter((p) => p.recommended_action === 'LIKELY_REJECT');
    if (toReject.length === 0) return;

    const rejectedIdsToAdd: string[] = [];
    const rejectedProposalIds = new Set<string>();
    toReject.forEach((p) => {
      rejectedProposalIds.add(p.proposal_id);
      const group = multiCardGroups[p.proposal_id] || p.ordered_card_ids || [];
      rejectedIdsToAdd.push(...group);
    });

    setRejectedCardIds((prev) => Array.from(new Set([...prev, ...rejectedIdsToAdd])));
    setMultiCardGroups((prev) => {
      const next = { ...prev };
      rejectedProposalIds.forEach((pid) => {
        delete next[pid];
      });
      return next;
    });
    setProposals((prev) =>
      prev.filter((p, idx) => idx < currentIndex || !rejectedProposalIds.has(p.proposal_id))
    );
    setIsDrawerOpen(false);
  }, [proposals, currentIndex, multiCardGroups]);

  // Shared helper: assign candidate to current proposal and cleanly detach from any source proposal/approval/rejection
  const reassignCandidateToCurrentProposal = useCallback(
    (
      candId: string,
      buildNextGroup: (group: string[]) => string[],
      forceNonStandalone: boolean
    ) => {
      if (!currentProposal) return;
      const targetId = currentProposal.proposal_id;

      // Compute how many earlier proposals become empty so currentIndex stays aligned
      let removedBeforeCurrent = 0;
      proposals.forEach((p, idx) => {
        if (p.proposal_id === targetId || idx >= currentIndex) return;
        const src = multiCardGroups[p.proposal_id] || p.ordered_card_ids || [];
        if (src.includes(candId) && src.filter((id) => id !== candId).length === 0) {
          removedBeforeCurrent += 1;
        }
      });

      setMultiCardGroups((prev) => {
        const next: Record<string, string[]> = {};
        Object.entries(prev).forEach(([pid, group]) => {
          if (pid === targetId) return;
          const remaining = group.filter((id) => id !== candId);
          if (remaining.length > 0) {
            next[pid] = remaining;
          }
        });
        const curGroup = prev[targetId] || currentProposal.ordered_card_ids || [];
        next[targetId] = buildNextGroup(curGroup);
        return next;
      });

      setProposals((prev) => {
        const updated: CorrelationProposal[] = [];
        prev.forEach((p) => {
          if (p.proposal_id === targetId) {
            const curGroup = p.ordered_card_ids || [];
            const nextGroup = buildNextGroup(curGroup);
            updated.push({
              ...p,
              ordered_card_ids: nextGroup,
              front_card_id: nextGroup[0],
              back_card_id: nextGroup[1] || null,
              card_ids: p.card_ids ? nextGroup : undefined,
              is_standalone: forceNonStandalone ? false : nextGroup.length <= 1,
            });
            return;
          }

          const origGroup = p.ordered_card_ids || [];
          const hasCard =
            origGroup.includes(candId) ||
            p.front_card_id === candId ||
            p.back_card_id === candId ||
            Boolean(p.card_ids?.includes(candId));

          if (!hasCard) {
            updated.push(p);
            return;
          }

          const remaining = origGroup.filter((id) => id !== candId);
          if (remaining.length === 0) {
            return;
          }

          updated.push({
            ...p,
            ordered_card_ids: remaining,
            front_card_id: remaining[0],
            back_card_id: remaining[1] || null,
            card_ids: p.card_ids ? remaining : undefined,
            is_standalone: remaining.length <= 1,
          });
        });
        return updated;
      });

      if (removedBeforeCurrent > 0) {
        setCurrentIndex((prevIdx) => Math.max(0, prevIdx - removedBeforeCurrent));
      }

      const removedSet = new Set([candId]);
      setApprovals((prev) =>
        prev
          .map((a) => (a.proposal_id === targetId ? a : stripCardsFromApproval(a, removedSet)))
          .filter((a): a is HitlApproval => a !== null)
      );

      setRejectedCardIds((prev) => prev.filter((id) => id !== candId));
    },
    [currentProposal, currentIndex, proposals, multiCardGroups]
  );

  // Drawer actions
  const handleSelectCandidateAsBack = useCallback(
    (candId: string) => {
      reassignCandidateToCurrentProposal(
        candId,
        (group) =>
          group.length > 0
            ? [group[0], candId, ...group.slice(2).filter((id) => id !== candId)]
            : [candId],
        true
      );
    },
    [reassignCandidateToCurrentProposal]
  );

  const handleAttachCandidateToGroup = useCallback(
    (candId: string) => {
      reassignCandidateToCurrentProposal(
        candId,
        (group) => (group.includes(candId) ? group : [...group, candId]),
        false
      );
    },
    [reassignCandidateToCurrentProposal]
  );

  const handleReorderGroup = useCallback((newOrder: string[]) => {
    if (!currentProposal) return;
    setMultiCardGroups((prev) => ({
      ...prev,
      [currentProposal.proposal_id]: newOrder,
    }));
    setProposals((prev) => {
      const copy = [...prev];
      copy[currentIndex] = {
        ...copy[currentIndex],
        ordered_card_ids: newOrder,
      };
      return copy;
    });
  }, [currentProposal, currentIndex]);

  const handleDetachCard = useCallback((cardId: string) => {
    if (!currentProposal) return;
    setMultiCardGroups((prev) => {
      const group = prev[currentProposal.proposal_id] || currentProposal.ordered_card_ids || [];
      const updated = group.filter((id) => id !== cardId);
      return {
        ...prev,
        [currentProposal.proposal_id]: updated,
      };
    });
    setProposals((prev) => {
      const copy = [...prev];
      const group = copy[currentIndex].ordered_card_ids || [];
      copy[currentIndex] = {
        ...copy[currentIndex],
        ordered_card_ids: group.filter((id) => id !== cardId),
      };
      return copy;
    });
  }, [currentProposal, currentIndex]);

  // Keyboard shortcut integration
  useKeyboard({
    enabled: !!currentProposal && !isDrawerOpen && !isInspectionModalOpen && !isSplitModalOpen && !isSubmitting,
    onApprove: handleApprove,
    onStandalone: handleStandalone,
    onReverse: handleReverse,
    onReject: handleReject,
    onToggleCandidates: handleToggleDrawer,
    onEscape: () => {
      setIsDrawerOpen(false);
      setIsInspectionModalOpen(false);
      setIsSplitModalOpen(false);
    },
  });

  // Submit approvals
  const handleSubmitApprovals = async () => {
    setIsSubmitting(true);
    setError(null);
    try {
      await api.approveHitl({
        session_id: sessionId,
        approvals,
        rejected_card_ids: rejectedCardIds,
        continue_pipeline: true,
      });
      onApprovalsCompleted();
    } catch (err: any) {
      setError(err.message || 'Failed to submit HITL approvals');
      setIsSubmitting(false);
    }
  };

  if (isLoading) {
    return (
      <div className="py-24 flex flex-col items-center justify-center gap-3 text-slate-500 dark:text-slate-400">
        <Loader2 className="w-8 h-8 animate-spin text-blue-500" />
        <span className="text-sm font-medium">Loading HITL correlation proposals...</span>
      </div>
    );
  }

  if (error && proposals.length === 0) {
    return (
      <div className="p-8 bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 rounded-xl text-center flex flex-col items-center gap-3">
        <AlertCircle className="w-8 h-8 text-rose-500" />
        <h3 className="text-base font-semibold text-rose-800 dark:text-rose-200">Unable to load HITL queue</h3>
        <p className="text-xs text-rose-600 dark:text-rose-400 max-w-md">{error}</p>
        <Button variant="secondary" size="sm" onClick={fetchProposals} leftIcon={<RefreshCw className="w-4 h-4" />}>
          Retry Fetch
        </Button>
      </div>
    );
  }

  const isQueueComplete = currentIndex >= proposals.length;

  return (
    <div className="flex flex-col gap-6" data-tour="rapid-queue">
      {/* Budget Cap HITL Item Banner */}
      {budgetItem && (
        <div
          role="alert"
          aria-label="Budget cap reached"
          className="p-5 bg-amber-50 dark:bg-amber-950/60 border border-amber-300 dark:border-amber-700 rounded-xl flex flex-col gap-3 shadow-xs"
        >
          <div className="flex items-center gap-2 text-amber-900 dark:text-amber-100 font-bold text-sm">
            <AlertTriangle className="w-5 h-5 text-amber-600 dark:text-amber-400" />
            <span>Budget Cap Reached &mdash; Pipeline Paused</span>
          </div>
          <p className="text-xs text-amber-800 dark:text-amber-200 leading-relaxed">
            {budgetItem.message ||
              'The pipeline has paused execution because the spending budget cap was reached. You can raise the cap to resume processing or stop the run.'}
          </p>
          <div className="flex flex-wrap items-center gap-3 pt-1">
            <Button
              variant="primary"
              size="sm"
              onClick={async () => {
                try {
                  await api.resumeSession(sessionId);
                  setBudgetItem(null);
                  fetchProposals();
                } catch (e: any) {
                  setError(e.message || 'Failed to resume session');
                }
              }}
              aria-label="Raise budget cap and resume processing"
            >
              Raise Cap &amp; Resume
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setBudgetItem(null);
                onApprovalsCompleted();
              }}
              aria-label="Stop processing"
            >
              Stop Pipeline
            </Button>
          </div>
        </div>
      )}

      {/* Bulk-Reject Toolbar for Likely Non-Recipe Proposals */}
      {!isQueueComplete && remainingLikelyRejectCount > 0 && (
        <div
          role="region"
          aria-label="Likely non-recipe triage"
          className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 bg-rose-50/80 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800 rounded-xl"
        >
          <div className="flex items-center gap-2 text-xs text-rose-900 dark:text-rose-200">
            <AlertTriangle className="w-4 h-4 text-rose-600 dark:text-rose-400 shrink-0" />
            <span>
              <strong>{remainingLikelyRejectCount}</strong> likely non-recipe / blank{' '}
              {remainingLikelyRejectCount === 1 ? 'card' : 'cards'} remaining in queue.
            </span>
          </div>
          <Button
            variant="danger"
            size="sm"
            onClick={handleBulkRejectLikelyNonRecipe}
          >
            Reject All Likely Non-Recipe ({remainingLikelyRejectCount})
          </Button>
        </div>
      )}

      {/* Workspace View */}
      {!isQueueComplete && currentProposal ? (
        <RapidQueueCard
          proposal={currentProposal}
          currentIndex={currentIndex}
          totalProposals={proposals.length}
          sessionId={sessionId}
          groupedCardIds={currentGroup}
          onApprove={handleApprove}
          onStandalone={handleStandalone}
          onReverse={handleReverse}
          onReject={handleReject}
          onToggleDrawer={handleToggleDrawer}
          onReorderGroup={handleReorderGroup}
          onDetachCard={handleDetachCard}
          onOpenInspectionModal={() => setIsInspectionModalOpen(true)}
          onSplitMultiRecipePage={() => setIsSplitModalOpen(true)}
        />
      ) : (
        /* Queue Finished Summary */
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-8 text-center flex flex-col items-center gap-5 shadow-xs">
          <div className="w-16 h-16 rounded-full bg-emerald-100 dark:bg-emerald-950/60 text-emerald-600 dark:text-emerald-400 flex items-center justify-center shadow-inner">
            <CheckCircle2 className="w-10 h-10" />
          </div>
          <div>
            <h3 className="text-lg font-bold text-slate-900 dark:text-slate-100">
              All Proposals Reviewed!
            </h3>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 max-w-sm">
              You have completed human review for all {proposals.length} correlation pairings. Ready to resume Gemini recipe transcription.
            </p>
          </div>

          <div className="grid grid-cols-2 gap-4 text-xs font-mono text-slate-700 dark:text-slate-300 w-full max-w-xs">
            <div className="p-3 bg-slate-50 dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
              <span className="text-[11px] text-slate-500 dark:text-slate-400 block font-sans">Approved Recipes</span>
              <strong className="text-lg font-bold text-emerald-600 dark:text-emerald-400">{approvals.length}</strong>
            </div>
            <div className="p-3 bg-slate-50 dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
              <span className="text-[11px] text-slate-500 dark:text-slate-400 block font-sans">Rejected Scans</span>
              <strong className="text-lg font-bold text-rose-600 dark:text-rose-400">{rejectedCardIds.length}</strong>
            </div>
          </div>

          {error && (
            <div className="p-3 bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 rounded-lg text-xs border border-rose-200 dark:border-rose-800">
              {error}
            </div>
          )}

          <div className="flex gap-3 mt-2">
            <Button
              variant="secondary"
              size="md"
              onClick={() => {
                if (initialProposals.length > 0) {
                  setProposals(initialProposals);
                  const restoredGroups: Record<string, string[]> = {};
                  initialProposals.forEach((p) => {
                    restoredGroups[p.proposal_id] = p.ordered_card_ids;
                  });
                  setMultiCardGroups(restoredGroups);
                }
                setCurrentIndex(0);
                setApprovals([]);
                setRejectedCardIds([]);
              }}
            >
              Restart Review
            </Button>
            <Button
              variant="success"
              size="lg"
              onClick={handleSubmitApprovals}
              isLoading={isSubmitting}
              rightIcon={<ArrowRight className="w-4 h-4" />}
            >
              Submit &amp; Start Transcription
            </Button>
          </div>
        </div>
      )}

      {/* Slide-out Candidate Drawer */}
      {currentProposal && (
        <CandidateDrawer
          isOpen={isDrawerOpen}
          onClose={() => setIsDrawerOpen(false)}
          frontCardId={currentGroup[0] || currentProposal.ordered_card_ids?.[0] || ''}
          selectedCardId={currentGroup[0] || currentProposal.ordered_card_ids?.[0] || ''}
          anchorImageUrl={
            (currentGroup[0] || currentProposal.ordered_card_ids?.[0])
              ? api.getCardImageUrl(currentGroup[0] || currentProposal.ordered_card_ids?.[0] || '', sessionId)
              : null
          }
          sessionId={sessionId}
          currentProposalId={currentProposal.proposal_id}
          candidates={candidates}
          currentBackCardId={currentGroup[1] || null}
          groupedCardIds={currentGroup}
          cardMembershipMap={cardMembershipMap}
          onSelectCandidateAsBack={handleSelectCandidateAsBack}
          onAttachCandidateToGroup={handleAttachCandidateToGroup}
          isLoading={loadingCandidates}
        />
      )}

      {/* Dedicated Multi-Card Full-Size Inspection Modal */}
      {currentProposal && (
        <MultiCardInspectionModal
          isOpen={isInspectionModalOpen}
          onClose={() => setIsInspectionModalOpen(false)}
          cardIds={currentGroup}
          sessionId={sessionId}
          proposalId={currentProposal.proposal_id}
          onReorder={handleReorderGroup}
          onDetach={handleDetachCard}
          onApprove={(orderedIds) => {
            handleReorderGroup(orderedIds);
            const approval: CardSequenceApproval = {
              proposal_id: currentProposal.proposal_id,
              ordered_card_ids: orderedIds,
              front_card_id: orderedIds[0],
              back_card_id: orderedIds[1] || null,
              card_ids: orderedIds,
              is_standalone: orderedIds.length === 1 || currentProposal.is_standalone,
              is_rejected: false,
              ...(currentProposal.regions && currentProposal.regions.length > 0
                ? { regions: currentProposal.regions }
                : {}),
            };
            setApprovals((prev) => deduplicateApprovals(prev, approval));
            setIsInspectionModalOpen(false);
            advanceQueue();
          }}
        />
      )}

      {/* Multi-Recipe Page Split Modal */}
      {currentProposal && (
        <MultiRecipeSplitModal
          isOpen={isSplitModalOpen}
          onClose={() => setIsSplitModalOpen(false)}
          cardId={currentGroup[0] || currentProposal.ordered_card_ids?.[0] || currentProposal.front_card_id || ''}
          imageUrl={
            (currentGroup[0] || currentProposal.ordered_card_ids?.[0] || currentProposal.front_card_id)
              ? api.getCardImageUrl(
                  currentGroup[0] || currentProposal.ordered_card_ids?.[0] || currentProposal.front_card_id || '',
                  sessionId
                )
              : null
          }
          initialTitles={currentProposal.visible_titles}
          initialRegions={currentProposal.regions}
          recipeCountEstimate={currentProposal.recipe_count_estimate}
          onCreateSplitProposals={handleCreateSplitProposals}
        />
      )}
    </div>
  );
};

