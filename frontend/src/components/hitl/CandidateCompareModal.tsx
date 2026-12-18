import React, { useEffect, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Check,
  Plus,
  Sparkles,
  AlertTriangle,
} from 'lucide-react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { CardViewerCanvas } from '../viewer/CardViewerCanvas';
import { VisualToolbar } from '../viewer/VisualToolbar';
import { useImageViewer } from '../../hooks/useImageViewer';
import { CorrelationCandidate } from '../../types/hitl';
import { formatScorePercent } from '../../utils/formatters';
import { api } from '../../utils/api';

export interface CandidateCompareModalProps {
  isOpen: boolean;
  onClose: () => void;
  anchorCardId: string;
  anchorImageUrl?: string | null;
  candidates: CorrelationCandidate[];
  initialCandidateIndex: number;
  currentBackCardId?: string | null;
  groupedCardIds?: string[];
  onSelectCandidateAsBack: (candidateId: string) => void;
  onAttachCandidateToGroup: (candidateId: string) => void;
  sessionId?: string;
}

/**
 * Full-resolution side-by-side comparison modal between the selected anchor card
 * and a candidate continuation card from the CandidateDrawer.
 */
export const CandidateCompareModal: React.FC<CandidateCompareModalProps> = ({
  isOpen,
  onClose,
  anchorCardId,
  anchorImageUrl,
  candidates,
  initialCandidateIndex,
  currentBackCardId,
  groupedCardIds = [],
  onSelectCandidateAsBack,
  onAttachCandidateToGroup,
  sessionId,
}) => {
  const viewer = useImageViewer();
  const [activeIndex, setActiveIndex] = useState<number>(initialCandidateIndex);

  useEffect(() => {
    if (isOpen) {
      const clamped = Math.max(0, Math.min(initialCandidateIndex, Math.max(0, candidates.length - 1)));
      setActiveIndex(clamped);
    }
    // Only reset index when modal opens or the clicked initial index changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, initialCandidateIndex]);

  const safeIndex = Math.max(0, Math.min(activeIndex, Math.max(0, candidates.length - 1)));
  const hasPrev = safeIndex > 0;
  const hasNext = safeIndex < candidates.length - 1;

  useEffect(() => {
    if (!isOpen) return;
    const handleNavKeys = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toUpperCase();
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target?.isContentEditable) {
        return;
      }
      if (e.key === 'ArrowLeft' && hasPrev) {
        e.preventDefault();
        setActiveIndex((idx) => Math.max(0, idx - 1));
      } else if (e.key === 'ArrowRight' && hasNext) {
        e.preventDefault();
        setActiveIndex((idx) => Math.min(candidates.length - 1, idx + 1));
      }
    };
    window.addEventListener('keydown', handleNavKeys);
    return () => window.removeEventListener('keydown', handleNavKeys);
  }, [isOpen, hasPrev, hasNext, candidates.length]);

  if (!isOpen || candidates.length === 0) {
    return null;
  }

  const activeCandidate = candidates[safeIndex];
  const candidateId = activeCandidate.candidate_card_id;
  const isCurrentBack = candidateId === currentBackCardId;
  const isGrouped = groupedCardIds.includes(candidateId);
  const scorePct = Math.round((activeCandidate.score || activeCandidate.composite_score || 0) * 100);

  const leftImageUrl =
    anchorImageUrl || (anchorCardId ? api.getCardImageUrl(anchorCardId, sessionId) : null);
  const rightImageUrl =
    activeCandidate.candidate_image_path ||
    (candidateId ? api.getCardImageUrl(candidateId, sessionId) : null);

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={`Side-by-Side Candidate Comparison (${safeIndex + 1} of ${candidates.length})`}
      maxWidth="full"
      footer={
        <div className="flex flex-wrap items-center justify-between gap-3 w-full">
          {/* Prev / Next Navigation */}
          <div className="flex items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setActiveIndex((idx) => Math.max(0, idx - 1))}
              disabled={!hasPrev}
              leftIcon={<ChevronLeft className="w-4 h-4" />}
              aria-label="Previous candidate"
            >
              Prev
            </Button>
            <span className="text-xs font-mono text-slate-600 dark:text-slate-400 px-1.5">
              Candidate {safeIndex + 1} / {candidates.length}
            </span>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setActiveIndex((idx) => Math.min(candidates.length - 1, idx + 1))}
              disabled={!hasNext}
              rightIcon={<ChevronRight className="w-4 h-4" />}
              aria-label="Next candidate"
            >
              Next
            </Button>
          </div>

          {/* Direct Assignment & Close Actions */}
          <div className="flex flex-wrap items-center gap-2.5">
            <Button
              variant="primary"
              size="sm"
              onClick={() => onSelectCandidateAsBack(candidateId)}
              disabled={isCurrentBack}
              leftIcon={isCurrentBack ? <Check className="w-4 h-4" /> : undefined}
            >
              {isCurrentBack ? 'Active Next Part' : 'Select as Next Part'}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => onAttachCandidateToGroup(candidateId)}
              disabled={isGrouped}
              leftIcon={<Plus className="w-4 h-4" />}
            >
              {isGrouped ? 'Attached to Group' : 'Attach to Group'}
            </Button>
            <Button variant="ghost" size="sm" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      }
    >
      <div className="flex flex-col gap-4" data-testid="candidate-compare-modal">
        {/* Subheader & Visual Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-3 p-3 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <Sparkles className="w-4 h-4 text-blue-500 shrink-0" />
            <span className="text-xs font-semibold text-slate-900 dark:text-slate-100">
              Anchor: <strong className="font-mono">{anchorCardId}</strong>
            </span>
            <span className="text-xs text-slate-400">vs.</span>
            <span className="text-xs font-semibold text-slate-900 dark:text-slate-100">
              Candidate: <strong className="font-mono">{candidateId}</strong>
            </span>
            <span className="px-2 py-0.5 text-[11px] font-bold font-mono rounded-full bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300 border border-blue-200 dark:border-blue-800">
              {scorePct}% Match
            </span>
            {activeCandidate.likely_reject && (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-semibold rounded-full bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300 border border-amber-300 dark:border-amber-800">
                <AlertTriangle className="w-3 h-3" />
                Likely Non-Recipe
                {activeCandidate.content_category ? ` (${activeCandidate.content_category})` : ''}
              </span>
            )}
          </div>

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

        {/* Dual Side-by-Side Comparison Viewports */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 min-h-[380px]">
          <div className="h-[400px] relative rounded-xl overflow-hidden border border-slate-200 dark:border-slate-800">
            <CardViewerCanvas
              imageUrl={leftImageUrl}
              cardId={anchorCardId}
              label="ANCHOR CARD"
              roleBadge="Selected Anchor"
              transform={viewer.transformFront}
              filters={viewer.filtersFront}
              onPan={(dx, dy) => viewer.pan(dx, dy, 'front')}
              onWheelZoom={(delta) => (delta > 0 ? viewer.zoomIn('front') : viewer.zoomOut('front'))}
            />
          </div>

          <div className="h-[400px] relative rounded-xl overflow-hidden border border-slate-200 dark:border-slate-800">
            <CardViewerCanvas
              imageUrl={rightImageUrl}
              cardId={candidateId}
              label={`CANDIDATE ${safeIndex + 1} OF ${candidates.length}`}
              roleBadge={`${scorePct}% Match`}
              transform={viewer.transformBack}
              filters={viewer.filtersBack}
              onPan={(dx, dy) => viewer.pan(dx, dy, 'back')}
              onWheelZoom={(delta) => (delta > 0 ? viewer.zoomIn('back') : viewer.zoomOut('back'))}
            />
          </div>
        </div>

        {/* Candidate Telemetry & Reasoning */}
        <div className="flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 bg-slate-50 dark:bg-slate-800/60 rounded-lg border border-slate-200 dark:border-slate-800 text-xs">
          <div className="flex items-center gap-4 font-mono text-slate-600 dark:text-slate-400">
            <span>
              Heuristic: <strong className="text-slate-900 dark:text-slate-100">{formatScorePercent(activeCandidate.heuristic_score)}</strong>
            </span>
            <span>
              Semantic: <strong className="text-slate-900 dark:text-slate-100">{formatScorePercent(activeCandidate.semantic_score)}</strong>
            </span>
          </div>
          {activeCandidate.reasoning_snippet && (
            <p className="text-slate-600 dark:text-slate-300 italic truncate max-w-2xl" title={activeCandidate.reasoning_snippet}>
              &ldquo;{activeCandidate.reasoning_snippet}&rdquo;
            </p>
          )}
        </div>
      </div>
    </Modal>
  );
};
