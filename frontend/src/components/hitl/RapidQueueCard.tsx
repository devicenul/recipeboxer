import React from 'react';
import { Check, UserX, ArrowLeftRight, X, Sparkles, Maximize2, AlertTriangle, Scissors, Layers } from 'lucide-react';
import { CorrelationProposal } from '../../types/hitl';
import { CardViewerCanvas } from '../viewer/CardViewerCanvas';
import { VisualToolbar } from '../viewer/VisualToolbar';
import { ConfidenceMeter } from './ConfidenceMeter';
import { MultiCardGrouping } from './MultiCardGrouping';
import { useImageViewer } from '../../hooks/useImageViewer';
import { HotkeyBadge } from '../common/HotkeyBadge';
import { api } from '../../utils/api';

export interface RapidQueueCardProps {
  proposal: CorrelationProposal;
  currentIndex: number;
  totalProposals: number;
  sessionId?: string;
  groupedCardIds?: string[];
  onApprove: () => void;
  onStandalone: () => void;
  onReverse: () => void;
  onReject: () => void;
  onToggleDrawer: () => void;
  onReorderGroup?: (order: string[]) => void;
  onDetachCard?: (cardId: string) => void;
  onOpenInspectionModal?: () => void;
  onSplitMultiRecipePage?: () => void;
}

export const RapidQueueCard: React.FC<RapidQueueCardProps> = ({
  proposal,
  currentIndex,
  totalProposals,
  sessionId,
  groupedCardIds = [],
  onApprove,
  onStandalone,
  onReverse,
  onReject,
  onToggleDrawer,
  onReorderGroup,
  onDetachCard,
  onOpenInspectionModal,
  onSplitMultiRecipePage,
}) => {
  const viewer = useImageViewer();

  const sequence = (groupedCardIds && groupedCardIds.length > 0)
    ? groupedCardIds
    : (proposal.ordered_card_ids && proposal.ordered_card_ids.length > 0)
    ? proposal.ordered_card_ids
    : [proposal.front_card_id, proposal.back_card_id].filter(Boolean) as string[];

  const totalParts = sequence.length || (proposal.is_standalone ? 1 : 2);
  const part1Id = sequence[0] || proposal.front_card_id || '';
  const part2Id = sequence[1] || proposal.back_card_id || null;

  const part1ImageUrl = part1Id ? api.getCardImageUrl(part1Id, sessionId) : null;
  const part2ImageUrl = part2Id ? api.getCardImageUrl(part2Id, sessionId) : null;
  const isStandalone = !part2Id || proposal.is_standalone || totalParts === 1;

  return (
    <div className="flex flex-col gap-4">
      {/* Header Bar: Telemetry, Index, Confidence */}
      <div className="flex flex-wrap items-center justify-between gap-4 p-4 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl shadow-xs">
        <div className="flex items-center gap-3">
          <span className="px-3 py-1 text-xs font-bold font-mono rounded-lg bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300">
            Proposal {currentIndex + 1} of {totalProposals}
          </span>
          <span className="text-xs text-slate-500 dark:text-slate-400">
            ID: <strong className="font-mono text-slate-700 dark:text-slate-300">{proposal.proposal_id}</strong>
          </span>
          {proposal.recommended_action === 'LIKELY_REJECT' && (
            <span
              role="status"
              aria-label="Likely Non-Recipe"
              className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-bold rounded-lg bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300 border border-rose-300 dark:border-rose-800"
            >
              <AlertTriangle className="w-3.5 h-3.5" />
              <span>Likely Non-Recipe</span>
            </span>
          )}
          {proposal.contains_multiple_recipes && (
            <span
              role="status"
              aria-label="Multi-Recipe Page"
              className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-bold rounded-lg bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300 border border-amber-300 dark:border-amber-800"
            >
              <Layers className="w-3.5 h-3.5" />
              <span>
                Multi-Recipe Page
                {proposal.recipe_count_estimate && proposal.recipe_count_estimate > 1
                  ? ` (${proposal.recipe_count_estimate})`
                  : ''}
              </span>
            </span>
          )}
          {proposal.regions && proposal.regions.length > 0 && (
            <span
              role="status"
              aria-label="Split Recipe Region"
              className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-semibold rounded-lg bg-teal-100 text-teal-800 dark:bg-teal-950 dark:text-teal-300 border border-teal-300 dark:border-teal-800"
            >
              <Scissors className="w-3.5 h-3.5" />
              <span>{proposal.regions[0].label || proposal.regions[0].region_id}</span>
            </span>
          )}
          {onSplitMultiRecipePage && (
            <button
              type="button"
              onClick={onSplitMultiRecipePage}
              className="flex items-center gap-1.5 px-3 py-1 text-xs font-semibold rounded-lg bg-amber-50 text-amber-800 hover:bg-amber-100 dark:bg-amber-950/60 dark:text-amber-300 dark:hover:bg-amber-900/70 border border-amber-200 dark:border-amber-800 transition-colors cursor-pointer"
              title="Split this page into multiple recipe regions"
            >
              <Scissors className="w-3.5 h-3.5" />
              <span>Split Page</span>
            </button>
          )}
          {groupedCardIds.length > 2 && onOpenInspectionModal && (
            <button
              type="button"
              onClick={onOpenInspectionModal}
              className="flex items-center gap-1.5 px-3 py-1 text-xs font-semibold rounded-lg bg-purple-100 text-purple-800 hover:bg-purple-200 dark:bg-purple-950 dark:text-purple-300 dark:hover:bg-purple-900 transition-colors cursor-pointer"
              title="Inspect all cards in full-size split view modal"
            >
              <Maximize2 className="w-3.5 h-3.5" />
              <span>Inspect All ({groupedCardIds.length} Cards)</span>
            </button>
          )}
        </div>

        {/* Global Toolbar for Dual Canvas Viewers */}
        <VisualToolbar
          linked={viewer.linked}
          onToggleLinked={() => viewer.setLinked(!viewer.linked)}
          onZoomIn={(target) => viewer.zoomIn(target)}
          onZoomOut={(target) => viewer.zoomOut(target)}
          onRotateCw={(target) => viewer.rotateCw(target)}
          onRotateCcw={(target) => viewer.rotateCcw(target)}
          onResetTransform={(target) => viewer.resetTransform(target)}
          filters={viewer.filtersFront}
          onChangeBrightness={(val) => viewer.setBrightness(val, 'both')}
          onChangeContrast={(val) => viewer.setContrast(val, 'both')}
          onToggleInvert={() => viewer.toggleInvert('both')}
          onResetFilters={() => viewer.resetFilters('both')}
          currentScale={viewer.transformFront.scale}
          showRotationTarget="both"
        />
      </div>

      {/* Dual Card Comparison Viewport */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 min-h-[420px]">
        {/* Left: Part 1 */}
        <div className="flex flex-col gap-2">
          <CardViewerCanvas
            imageUrl={part1ImageUrl}
            cardId={part1Id}
            label={totalParts > 1 ? `PART 1 OF ${totalParts}` : 'PART 1 OF 1'}
            roleBadge={`Part 1 of ${totalParts}`}
            transform={viewer.transformFront}
            filters={viewer.filtersFront}
            onPan={(dx, dy) => viewer.pan(dx, dy, 'front')}
            onWheelZoom={(delta) => (delta > 0 ? viewer.zoomIn('front') : viewer.zoomOut('front'))}
          />
        </div>

        {/* Right: Part 2 / Standalone Placeholder */}
        <div className="flex flex-col gap-2">
          <CardViewerCanvas
            imageUrl={part2ImageUrl}
            cardId={part2Id || undefined}
            label={part2Id ? `PART 2 OF ${totalParts}` : 'STANDALONE RECIPE'}
            roleBadge={part2Id ? `Part 2 of ${totalParts}` : undefined}
            transform={viewer.transformBack}
            filters={viewer.filtersBack}
            onPan={(dx, dy) => viewer.pan(dx, dy, 'back')}
            onWheelZoom={(delta) => (delta > 0 ? viewer.zoomIn('back') : viewer.zoomOut('back'))}
            isStandalonePlaceholder={isStandalone}
          />
        </div>
      </div>

      {/* Multi-Card Grouping Tray (if 3+ cards attached) */}
      {groupedCardIds.length > 2 && onReorderGroup && onDetachCard && (
        <MultiCardGrouping
          cardIds={groupedCardIds}
          sessionId={sessionId}
          onReorder={onReorderGroup}
          onDetach={onDetachCard}
          onOpenInspectionModal={onOpenInspectionModal}
        />
      )}

      {/* Confidence & Continuity Breakdown with Calibrated Evidence */}
      <ConfidenceMeter
        confidence={proposal.confidence}
        pLink={proposal.p_link}
        heuristicScore={proposal.heuristic_score}
        semanticScore={proposal.semantic_score}
        reasoningSnippet={proposal.continuity_explanation}
        semanticVerified={proposal.semantic_verified}
        degradedReason={proposal.degraded_reason}
        evidenceQuotes={proposal.evidence_quotes || proposal.set_verification?.evidence_quotes || []}
        flags={proposal.flags || proposal.set_verification?.flags || []}
        isLowConfidence={proposal.is_low_confidence}
      />

      {proposal.recommended_action === 'LIKELY_REJECT' && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 text-xs text-rose-800 dark:text-rose-200"
        >
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-rose-600 dark:text-rose-400 shrink-0" />
            <span>
              <strong>Suggested Reject:</strong> Classified as likely non-recipe or blank scan. Press{' '}
              <kbd className="px-1.5 py-0.5 rounded bg-rose-100 dark:bg-rose-900 font-mono">X</kbd> to reject or keep manually.
            </span>
          </div>
        </div>
      )}

      {/* Action Buttons with Keyboard Hotkeys */}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 pt-2">
        {/* 1. Approve */}
        <button
          type="button"
          onClick={onApprove}
          className="flex items-center justify-center gap-2 p-3 bg-emerald-600 hover:bg-emerald-700 text-white font-semibold text-xs rounded-xl shadow-md transition-all cursor-pointer"
        >
          <Check className="w-4 h-4" />
          <span>Approve</span>
          <HotkeyBadge hotkey="Space" className="bg-emerald-800 text-white border-emerald-700" />
        </button>

        {/* 2. Standalone */}
        <button
          type="button"
          onClick={onStandalone}
          className="flex items-center justify-center gap-2 p-3 bg-blue-600 hover:bg-blue-700 text-white font-semibold text-xs rounded-xl shadow-md transition-all cursor-pointer"
        >
          <UserX className="w-4 h-4" />
          <span>Standalone</span>
          <HotkeyBadge hotkey="S" className="bg-blue-800 text-white border-blue-700" />
        </button>

        {/* 3. Reverse Roles / Sequence */}
        <button
          type="button"
          onClick={onReverse}
          disabled={totalParts <= 1}
          className="flex items-center justify-center gap-2 p-3 bg-purple-600 hover:bg-purple-700 text-white font-semibold text-xs rounded-xl shadow-md transition-all cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
        >
          <ArrowLeftRight className="w-4 h-4" />
          <span>Reverse</span>
          <HotkeyBadge hotkey="B" className="bg-purple-800 text-white border-purple-700" />
        </button>

        {/* 4. Reject */}
        <button
          type="button"
          onClick={onReject}
          className="flex items-center justify-center gap-2 p-3 bg-rose-600 hover:bg-rose-700 text-white font-semibold text-xs rounded-xl shadow-md transition-all cursor-pointer"
        >
          <X className="w-4 h-4" />
          <span>Reject</span>
          <HotkeyBadge hotkey="X" className="bg-rose-800 text-white border-rose-700" />
        </button>

        {/* 5. Candidate Drawer */}
        <button
          type="button"
          onClick={onToggleDrawer}
          className="col-span-2 sm:col-span-1 flex items-center justify-center gap-2 p-3 bg-slate-700 hover:bg-slate-800 text-white font-semibold text-xs rounded-xl shadow-md transition-all cursor-pointer"
        >
          <Sparkles className="w-4 h-4 text-amber-400" />
          <span>Candidates</span>
          <HotkeyBadge hotkey="M" className="bg-slate-900 text-white border-slate-700" />
        </button>
      </div>
    </div>
  );
};

