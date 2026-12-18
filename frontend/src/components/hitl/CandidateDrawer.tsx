import React, { useMemo, useState } from 'react';
import {
  X,
  Sparkles,
  Plus,
  Check,
  ImageOff,
  Loader2,
  ZoomIn,
  ChevronDown,
  ChevronRight,
  AlertTriangle,
  Eye,
  EyeOff,
} from 'lucide-react';
import { CardMembershipInfo, CorrelationCandidate } from '../../types/hitl';
import { formatScorePercent } from '../../utils/formatters';
import { CardHoverPreview } from '../common/CardHoverPreview';
import { CandidateCompareModal } from './CandidateCompareModal';

export interface CandidateDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  selectedCardId?: string;
  frontCardId?: string;
  anchorImageUrl?: string | null;
  sessionId?: string;
  currentProposalId?: string | null;
  candidates: CorrelationCandidate[];
  currentBackCardId?: string | null;
  groupedCardIds?: string[];
  cardMembershipMap?: Record<string, CardMembershipInfo>;
  onSelectCandidateAsBack: (candidateId: string) => void;
  onAttachCandidateToGroup: (candidateId: string) => void;
  isLoading?: boolean;
}

interface ClassifiedCandidate {
  candidate: CorrelationCandidate;
  isCurrentBack: boolean;
  isGrouped: boolean;
  isRejected: boolean;
  isApproved: boolean;
  isOtherGroup: boolean;
  isAlreadyGroupedOrApproved: boolean;
  groupSize: number;
  proposalIndex?: number;
  proposalId?: string | null;
}

function classifyCandidate(
  cand: CorrelationCandidate,
  currentBackCardId: string | null | undefined,
  groupedCardIds: string[],
  currentProposalId: string | null | undefined,
  cardMembershipMap?: Record<string, CardMembershipInfo>
): ClassifiedCandidate {
  const isCurrentBack = cand.candidate_card_id === currentBackCardId;
  const isGrouped = groupedCardIds.includes(cand.candidate_card_id);
  const isInCurrentGroup = isCurrentBack || isGrouped;

  const membership = cardMembershipMap?.[cand.candidate_card_id];
  const isRejected = !isInCurrentGroup && membership?.status === 'rejected';
  const isApproved = !isInCurrentGroup && membership?.status === 'approved';

  const groupSize = membership?.groupSize ?? cand.current_group_size ?? 1;
  const proposalId = membership?.proposalId ?? cand.current_proposal_id ?? null;

  const isOtherGroup =
    !isInCurrentGroup &&
    !isRejected &&
    !isApproved &&
    (membership
      ? !membership.isCurrentGroup && membership.status === 'grouped' && membership.groupSize >= 2
      : Boolean(cand.current_proposal_id) &&
        cand.current_proposal_id !== currentProposalId &&
        (cand.current_group_size ?? 1) >= 2);

  return {
    candidate: cand,
    isCurrentBack,
    isGrouped,
    isRejected,
    isApproved,
    isOtherGroup,
    isAlreadyGroupedOrApproved: isOtherGroup || isApproved,
    groupSize,
    proposalIndex: membership?.proposalIndex,
    proposalId,
  };
}

function getScoreColor(pct: number): string {
  if (pct >= 80) {
    return 'text-emerald-600 dark:text-emerald-400 bg-emerald-50 dark:bg-emerald-950/60 border-emerald-200 dark:border-emerald-800';
  }
  if (pct >= 50) {
    return 'text-amber-600 dark:text-amber-400 bg-amber-50 dark:bg-amber-950/60 border-amber-200 dark:border-amber-800';
  }
  return 'text-rose-600 dark:text-rose-400 bg-rose-50 dark:bg-rose-950/60 border-rose-200 dark:border-rose-800';
}

export const CandidateDrawer: React.FC<CandidateDrawerProps> = ({
  isOpen,
  onClose,
  selectedCardId,
  frontCardId,
  anchorImageUrl,
  sessionId,
  currentProposalId,
  candidates,
  currentBackCardId,
  groupedCardIds = [],
  cardMembershipMap,
  onSelectCandidateAsBack,
  onAttachCandidateToGroup,
  isLoading = false,
}) => {
  const [showAlreadyGrouped, setShowAlreadyGrouped] = useState<boolean>(false);
  const [showRejected, setShowRejected] = useState<boolean>(false);
  const [isLikelyRejectExpanded, setIsLikelyRejectExpanded] = useState<boolean>(false);
  const [compareCandidateId, setCompareCandidateId] = useState<string | null>(null);

  const classified = useMemo(
    () =>
      candidates.map((cand) =>
        classifyCandidate(cand, currentBackCardId, groupedCardIds, currentProposalId, cardMembershipMap)
      ),
    [candidates, currentBackCardId, groupedCardIds, currentProposalId, cardMembershipMap]
  );

  const groupedOrApprovedCount = useMemo(
    () => classified.filter((item) => item.isAlreadyGroupedOrApproved).length,
    [classified]
  );

  const rejectedCount = useMemo(
    () => classified.filter((item) => item.isRejected).length,
    [classified]
  );

  const visibleClassified = useMemo(
    () =>
      classified.filter((item) => {
        if (item.isAlreadyGroupedOrApproved && !showAlreadyGrouped) return false;
        if (item.isRejected && !showRejected) return false;
        return true;
      }),
    [classified, showAlreadyGrouped, showRejected]
  );

  const regularVisible = useMemo(
    () => visibleClassified.filter((item) => !item.candidate.likely_reject),
    [visibleClassified]
  );

  const likelyRejectVisible = useMemo(
    () => visibleClassified.filter((item) => item.candidate.likely_reject === true),
    [visibleClassified]
  );

  const orderedVisibleCandidates = useMemo(
    () => [...regularVisible, ...likelyRejectVisible].map((item) => item.candidate),
    [regularVisible, likelyRejectVisible]
  );

  if (!isOpen) return null;

  const displayCardId = selectedCardId || frontCardId || '';
  const compareIndex = compareCandidateId
    ? orderedVisibleCandidates.findIndex((c) => c.candidate_card_id === compareCandidateId)
    : -1;

  const renderCandidateCard = (item: ClassifiedCandidate) => {
    const {
      candidate: cand,
      isCurrentBack,
      isGrouped,
      isRejected,
      isApproved,
      isOtherGroup,
      groupSize,
      proposalIndex,
    } = item;
    const scorePct = Math.round((cand.score || cand.composite_score || 0) * 100);

    const groupBadgeLabel = isRejected
      ? 'Rejected'
      : isApproved
      ? 'Approved'
      : isOtherGroup
      ? proposalIndex
        ? `In Group #${proposalIndex} (${groupSize} cards)`
        : `In Group (${groupSize} cards)`
      : null;

    const groupBadgeStyle = isRejected
      ? 'bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300 border-rose-300 dark:border-rose-800'
      : isApproved
      ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300 border-emerald-300 dark:border-emerald-800'
      : 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300 border-amber-300 dark:border-amber-800';

    return (
      <div
        key={cand.candidate_card_id}
        data-testid={`candidate-card-${cand.candidate_card_id}`}
        className={`p-3.5 sm:p-4 rounded-xl border transition-all flex flex-col gap-3 box-border w-full ${
          isCurrentBack
            ? 'border-blue-500 bg-blue-50/40 dark:bg-blue-950/30 ring-1 ring-blue-500'
            : isGrouped
            ? 'border-purple-500 bg-purple-50/40 dark:bg-purple-950/30'
            : 'border-slate-200 dark:border-slate-800 bg-slate-50/60 dark:bg-slate-850/60 hover:border-slate-300 dark:hover:border-slate-700'
        }`}
      >
        {/* Top Row: Thumbnail + Scores */}
        <div className="flex items-start gap-3 min-w-0">
          <CardHoverPreview
            cardId={cand.candidate_card_id}
            imageUrl={cand.candidate_image_path}
            title={`Candidate: ${cand.candidate_card_id}`}
            subtitle={`Confidence: ${scorePct}% | Heuristic: ${formatScorePercent(cand.heuristic_score)} | Semantic: ${formatScorePercent(cand.semantic_score)}`}
          >
            <button
              type="button"
              onClick={() => setCompareCandidateId(cand.candidate_card_id)}
              className="w-16 h-20 bg-slate-200 dark:bg-slate-900 rounded-lg overflow-hidden border border-slate-300 dark:border-slate-700 shrink-0 cursor-pointer relative group block p-0 focus:outline-none focus:ring-2 focus:ring-blue-500"
              title="Click to zoom & compare side-by-side"
              aria-label={`Compare ${cand.candidate_card_id} side-by-side`}
            >
              {cand.candidate_image_path ? (
                <img
                  src={cand.candidate_image_path}
                  alt={cand.candidate_card_id}
                  className="w-full h-full object-cover"
                  onError={(e) => {
                    (e.target as HTMLElement).style.display = 'none';
                  }}
                />
              ) : (
                <div className="w-full h-full flex items-center justify-center text-slate-400">
                  <ImageOff className="w-5 h-5" />
                </div>
              )}
              <span className="absolute bottom-1 right-1 p-0.5 rounded bg-slate-900/70 text-white opacity-80 group-hover:opacity-100 transition-opacity">
                <ZoomIn className="w-3 h-3" />
              </span>
            </button>
          </CardHoverPreview>

          <div className="flex-1 min-w-0 flex flex-col justify-between min-h-20">
            <div className="flex items-center justify-between gap-2">
              <span
                className="font-mono text-xs font-bold text-slate-900 dark:text-slate-100 truncate"
                title={cand.candidate_card_id}
              >
                {cand.candidate_card_id}
              </span>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() => setCompareCandidateId(cand.candidate_card_id)}
                  className="p-1 text-slate-500 hover:text-blue-600 dark:text-slate-400 dark:hover:text-blue-400 rounded-md hover:bg-slate-200/70 dark:hover:bg-slate-800 cursor-pointer"
                  title="Zoom & compare side-by-side"
                  aria-label={`Zoom compare ${cand.candidate_card_id}`}
                >
                  <ZoomIn className="w-3.5 h-3.5" />
                </button>
                <span className={`px-2 py-0.5 text-xs font-bold font-mono rounded-full border shrink-0 ${getScoreColor(scorePct)}`}>
                  {scorePct}%
                </span>
              </div>
            </div>

            {(groupBadgeLabel || cand.content_category) && (
              <div className="flex flex-wrap items-center gap-1.5 mt-1">
                {groupBadgeLabel && (
                  <span
                    className={`px-2 py-0.5 text-[10px] font-semibold rounded-full border ${groupBadgeStyle}`}
                  >
                    {groupBadgeLabel}
                  </span>
                )}
                {cand.likely_reject && cand.content_category && (
                  <span className="px-2 py-0.5 text-[10px] font-semibold rounded-full bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300 border border-slate-300 dark:border-slate-700">
                    {cand.content_category}
                  </span>
                )}
              </div>
            )}

            <div className="text-[11px] text-slate-500 dark:text-slate-400 flex flex-col gap-0.5 mt-1 font-mono">
              <div className="truncate">
                Heuristic: <strong>{formatScorePercent(cand.heuristic_score)}</strong>
              </div>
              <div className="truncate">
                Semantic: <strong>{formatScorePercent(cand.semantic_score)}</strong>
              </div>
            </div>
          </div>
        </div>

        {/* Reasoning Snippet */}
        {cand.reasoning_snippet && (
          <p className="text-xs text-slate-600 dark:text-slate-400 italic bg-white dark:bg-slate-900 p-2 rounded-lg border border-slate-200/60 dark:border-slate-800 leading-relaxed break-words">
            &ldquo;{cand.reasoning_snippet}&rdquo;
          </p>
        )}

        {/* Actions */}
        <div className="flex items-center gap-2 pt-1 w-full box-border">
          <button
            type="button"
            onClick={() => onSelectCandidateAsBack(cand.candidate_card_id)}
            disabled={isCurrentBack}
            className={`flex-1 min-w-0 flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-semibold rounded-lg transition-all cursor-pointer truncate ${
              isCurrentBack
                ? 'bg-blue-600 text-white cursor-default'
                : 'bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300 hover:bg-blue-200 dark:hover:bg-blue-900'
            }`}
          >
            {isCurrentBack ? <Check className="w-3.5 h-3.5 shrink-0" /> : null}
            <span className="truncate">{isCurrentBack ? 'Active Next Part' : 'Select as Next Part'}</span>
          </button>

          <button
            type="button"
            onClick={() => onAttachCandidateToGroup(cand.candidate_card_id)}
            disabled={isGrouped}
            className={`shrink-0 flex items-center justify-center gap-1 px-3.5 py-2 text-xs font-semibold rounded-lg transition-all cursor-pointer ${
              isGrouped
                ? 'bg-purple-600 text-white cursor-default'
                : 'bg-purple-100 text-purple-800 dark:bg-purple-950 dark:text-purple-300 hover:bg-purple-200 dark:hover:bg-purple-900'
            }`}
            title="Attach as Next Part (Part N+1)"
          >
            <Plus className="w-3.5 h-3.5 shrink-0" />
            <span>{isGrouped ? 'Attached' : 'Attach'}</span>
          </button>
        </div>
      </div>
    );
  };

  return (
    <div className="fixed inset-0 z-50 overflow-hidden">
      {/* Backdrop */}
      <div
        onClick={onClose}
        className="absolute inset-0 bg-black/50 backdrop-blur-xs transition-opacity animate-in fade-in"
      />

      <div className="absolute inset-y-0 right-0 max-w-full flex pl-0 sm:pl-6 md:pl-10">
        <div
          className="w-full sm:w-[480px] md:w-[520px] max-w-full bg-white dark:bg-slate-900 border-l border-slate-200 dark:border-slate-800 shadow-2xl flex flex-col animate-in slide-in-from-right duration-200 overflow-hidden"
          data-tour="candidate-drawer"
        >
          {/* Drawer Header */}
          <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 flex flex-col gap-3 shrink-0">
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-base font-bold text-slate-900 dark:text-slate-100 flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-blue-500 shrink-0" />
                  <span>Candidate Correlation Drawer</span>
                </h3>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5 truncate max-w-[280px] sm:max-w-sm">
                  Selected Card: <strong className="font-mono text-slate-800 dark:text-slate-200">{displayCardId}</strong>
                </p>
              </div>
              <button
                onClick={onClose}
                className="p-1.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800 cursor-pointer shrink-0"
                title="Close drawer [Esc]"
                aria-label="Close drawer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* 1-Click Filter Toggles */}
            {!isLoading && candidates.length > 0 && (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowAlreadyGrouped((prev) => !prev)}
                  aria-pressed={showAlreadyGrouped}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition-colors cursor-pointer ${
                    showAlreadyGrouped
                      ? 'border-amber-500 bg-amber-50 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300'
                      : 'border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/70 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
                  }`}
                >
                  {showAlreadyGrouped ? <Eye className="w-3 h-3" /> : <EyeOff className="w-3 h-3" />}
                  <span>Show already grouped ({groupedOrApprovedCount})</span>
                </button>

                <button
                  type="button"
                  onClick={() => setShowRejected((prev) => !prev)}
                  aria-pressed={showRejected}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition-colors cursor-pointer ${
                    showRejected
                      ? 'border-rose-500 bg-rose-50 text-rose-800 dark:bg-rose-950/60 dark:text-rose-300'
                      : 'border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/70 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
                  }`}
                >
                  {showRejected ? <Eye className="w-3 h-3" /> : <EyeOff className="w-3 h-3" />}
                  <span>Show rejected ({rejectedCount})</span>
                </button>
              </div>
            )}
          </div>

          {/* Drawer Content */}
          <div className="flex-1 overflow-y-auto overflow-x-hidden p-4 sm:p-5 flex flex-col gap-4">
            {isLoading ? (
              <div className="py-16 flex flex-col items-center justify-center gap-3 text-slate-400">
                <Loader2 className="w-8 h-8 animate-spin text-blue-500" />
                <span className="text-xs">Computing visual and semantic features...</span>
              </div>
            ) : candidates.length === 0 ? (
              <div className="py-16 text-center text-xs text-slate-500 dark:text-slate-400 flex flex-col items-center gap-3">
                <ImageOff className="w-8 h-8 text-slate-400" />
                <div>
                  <p className="font-semibold text-slate-700 dark:text-slate-300">
                    No alternative candidates found
                  </p>
                  <p className="mt-1 max-w-xs">
                    All scans are assigned or no other cards match handwriting/tone heuristics.
                  </p>
                </div>
              </div>
            ) : regularVisible.length === 0 && likelyRejectVisible.length === 0 ? (
              <div className="py-12 text-center text-xs text-slate-500 dark:text-slate-400 flex flex-col items-center gap-2">
                <EyeOff className="w-7 h-7 text-slate-400" />
                <p className="font-semibold text-slate-700 dark:text-slate-300">
                  All {candidates.length} candidates are hidden by filters
                </p>
                <p className="max-w-xs">
                  Toggle &ldquo;Show already grouped&rdquo; or &ldquo;Show rejected&rdquo; above to inspect assigned or rejected cards.
                </p>
              </div>
            ) : (
              <>
                {regularVisible.map(renderCandidateCard)}

                {/* Collapsible Likely Non-Recipe / Blank Footer */}
                {likelyRejectVisible.length > 0 && (
                  <div
                    className="mt-2 border border-amber-200 dark:border-amber-900/70 rounded-xl bg-amber-50/40 dark:bg-amber-950/20 overflow-hidden"
                    data-testid="likely-reject-footer"
                  >
                    <button
                      type="button"
                      onClick={() => setIsLikelyRejectExpanded((prev) => !prev)}
                      aria-expanded={isLikelyRejectExpanded}
                      className="w-full px-3.5 py-2.5 flex items-center justify-between text-xs font-semibold text-amber-900 dark:text-amber-200 hover:bg-amber-100/60 dark:hover:bg-amber-950/40 transition-colors cursor-pointer"
                    >
                      <span className="flex items-center gap-2">
                        <AlertTriangle className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0" />
                        <span>Likely Non-Recipe / Blank ({likelyRejectVisible.length})</span>
                      </span>
                      {isLikelyRejectExpanded ? (
                        <ChevronDown className="w-4 h-4 shrink-0" />
                      ) : (
                        <ChevronRight className="w-4 h-4 shrink-0" />
                      )}
                    </button>

                    {isLikelyRejectExpanded && (
                      <div className="p-3 pt-1 flex flex-col gap-3 border-t border-amber-200/70 dark:border-amber-900/60">
                        {likelyRejectVisible.map(renderCandidateCard)}
                      </div>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>

      {/* Side-by-Side Zoom Comparison Modal */}
      <CandidateCompareModal
        isOpen={compareIndex >= 0}
        onClose={() => setCompareCandidateId(null)}
        anchorCardId={displayCardId}
        anchorImageUrl={anchorImageUrl}
        candidates={orderedVisibleCandidates}
        initialCandidateIndex={Math.max(0, compareIndex)}
        currentBackCardId={currentBackCardId}
        groupedCardIds={groupedCardIds}
        onSelectCandidateAsBack={onSelectCandidateAsBack}
        onAttachCandidateToGroup={onAttachCandidateToGroup}
        sessionId={sessionId}
      />
    </div>
  );
};
