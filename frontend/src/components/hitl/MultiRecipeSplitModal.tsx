import React, { useEffect, useState } from 'react';
import { Scissors, Plus, Trash2, Columns2, Rows2, Rows3, ImageOff } from 'lucide-react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { CardRegion } from '../../types/hitl';

export interface MultiRecipeSplitModalProps {
  isOpen: boolean;
  onClose: () => void;
  cardId: string;
  imageUrl: string | null;
  initialTitles?: string[];
  initialRegions?: CardRegion[];
  recipeCountEstimate?: number;
  onCreateSplitProposals: (regions: CardRegion[]) => void;
}

type BBox = [number, number, number, number];

const REGION_PALETTE = [
  {
    border: 'border-blue-500',
    bg: 'bg-blue-500/15',
    activeBg: 'bg-blue-500/25',
    badge: 'bg-blue-600 text-white',
    dot: 'bg-blue-500',
  },
  {
    border: 'border-emerald-500',
    bg: 'bg-emerald-500/15',
    activeBg: 'bg-emerald-500/25',
    badge: 'bg-emerald-600 text-white',
    dot: 'bg-emerald-500',
  },
  {
    border: 'border-amber-500',
    bg: 'bg-amber-500/15',
    activeBg: 'bg-amber-500/25',
    badge: 'bg-amber-600 text-white',
    dot: 'bg-amber-500',
  },
  {
    border: 'border-purple-500',
    bg: 'bg-purple-500/15',
    activeBg: 'bg-purple-500/25',
    badge: 'bg-purple-600 text-white',
    dot: 'bg-purple-500',
  },
  {
    border: 'border-rose-500',
    bg: 'bg-rose-500/15',
    activeBg: 'bg-rose-500/25',
    badge: 'bg-rose-600 text-white',
    dot: 'bg-rose-500',
  },
  {
    border: 'border-cyan-500',
    bg: 'bg-cyan-500/15',
    activeBg: 'bg-cyan-500/25',
    badge: 'bg-cyan-600 text-white',
    dot: 'bg-cyan-500',
  },
];

const MIN_SPAN = 0.05;

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

function clampBBox(bbox: BBox): BBox {
  const ymin = Math.max(0, Math.min(1 - MIN_SPAN, round2(bbox[0])));
  const xmin = Math.max(0, Math.min(1 - MIN_SPAN, round2(bbox[1])));
  const ymax = Math.max(ymin + MIN_SPAN, Math.min(1, round2(bbox[2])));
  const xmax = Math.max(xmin + MIN_SPAN, Math.min(1, round2(bbox[3])));
  return [ymin, xmin, ymax, xmax];
}

function buildPresetRegions(
  cardId: string,
  bboxes: BBox[],
  existingLabels: (string | null | undefined)[] = []
): CardRegion[] {
  return bboxes.map((bbox, idx) => ({
    region_id: `${cardId}__r${idx + 1}`,
    parent_card_id: cardId,
    bbox: clampBBox(bbox),
    label: existingLabels[idx] ?? null,
    role: 'recipe',
  }));
}

function buildDefaultRegions(
  cardId: string,
  countEstimate?: number,
  initialTitles?: string[],
  initialRegions?: CardRegion[]
): CardRegion[] {
  if (initialRegions && initialRegions.length >= 2) {
    return initialRegions.map((r, idx) => ({
      region_id: r.region_id || `${cardId}__r${idx + 1}`,
      parent_card_id: r.parent_card_id || cardId,
      bbox: clampBBox(r.bbox || [0, 0, 1, 1]),
      label: r.label ?? initialTitles?.[idx] ?? null,
      role: r.role ?? 'recipe',
    }));
  }

  const count = Math.max(2, Math.min(countEstimate || 2, 6));
  const bboxes: BBox[] = Array.from({ length: count }, (_, idx) => [
    round2(idx / count),
    0,
    round2((idx + 1) / count),
    1,
  ]);
  return buildPresetRegions(cardId, bboxes, initialTitles || []);
}

export const MultiRecipeSplitModal: React.FC<MultiRecipeSplitModalProps> = ({
  isOpen,
  onClose,
  cardId,
  imageUrl,
  initialTitles,
  initialRegions,
  recipeCountEstimate,
  onCreateSplitProposals,
}) => {
  const [regions, setRegions] = useState<CardRegion[]>(() =>
    buildDefaultRegions(cardId, recipeCountEstimate, initialTitles, initialRegions)
  );
  const [activeIndex, setActiveIndex] = useState<number>(0);

  useEffect(() => {
    if (isOpen) {
      setRegions(buildDefaultRegions(cardId, recipeCountEstimate, initialTitles, initialRegions));
      setActiveIndex(0);
    }
  }, [isOpen, cardId, recipeCountEstimate, initialTitles, initialRegions]);

  if (!isOpen) return null;

  const getRegionBBox = (region: CardRegion): BBox => region.bbox || [0, 0, 1, 1];

  const handleApplyPreset = (bboxes: BBox[]) => {
    const labels = regions.map((r, i) => r.label ?? initialTitles?.[i] ?? null);
    setRegions(buildPresetRegions(cardId, bboxes, labels));
    setActiveIndex(0);
  };

  const handleAddRegion = () => {
    const nextIdx = regions.length + 1;
    const existingIds = new Set(regions.map((r) => r.region_id));
    let suffix = nextIdx;
    while (existingIds.has(`${cardId}__r${suffix}`)) {
      suffix += 1;
    }
    const newRegion: CardRegion = {
      region_id: `${cardId}__r${suffix}`,
      parent_card_id: cardId,
      bbox: [0.25, 0.1, 0.75, 0.9],
      label: initialTitles?.[regions.length] ?? null,
      role: 'recipe',
    };
    setRegions((prev) => [...prev, newRegion]);
    setActiveIndex(regions.length);
  };

  const handleRemoveRegion = (idx: number) => {
    if (regions.length <= 2) return;
    setRegions((prev) => prev.filter((_, i) => i !== idx));
    setActiveIndex((prev) => Math.max(0, Math.min(prev, regions.length - 2)));
  };

  const handleLabelChange = (idx: number, value: string) => {
    setRegions((prev) =>
      prev.map((r, i) => (i === idx ? { ...r, label: value } : r))
    );
  };

  const handleBoundChange = (idx: number, coordIndex: 0 | 1 | 2 | 3, percentValue: number) => {
    const clampedPct = Math.max(0, Math.min(100, percentValue));
    const normalized = round2(clampedPct / 100);

    setRegions((prev) =>
      prev.map((r, i) => {
        if (i !== idx) return r;
        const [ymin, xmin, ymax, xmax] = getRegionBBox(r);
        let next: BBox = [ymin, xmin, ymax, xmax];
        if (coordIndex === 0) {
          next[0] = Math.min(normalized, round2(ymax - MIN_SPAN));
        } else if (coordIndex === 1) {
          next[1] = Math.min(normalized, round2(xmax - MIN_SPAN));
        } else if (coordIndex === 2) {
          next[2] = Math.max(normalized, round2(ymin + MIN_SPAN));
        } else {
          next[3] = Math.max(normalized, round2(xmin + MIN_SPAN));
        }
        return { ...r, bbox: clampBBox(next) };
      })
    );
  };

  const isValid =
    regions.length >= 2 &&
    regions.every((r) => {
      const [ymin, xmin, ymax, xmax] = getRegionBBox(r);
      return ymax > ymin && xmax > xmin;
    });

  const handleSubmit = () => {
    if (!isValid) return;
    const finalized: CardRegion[] = regions.map((r, idx) => ({
      region_id: r.region_id || `${cardId}__r${idx + 1}`,
      parent_card_id: r.parent_card_id || cardId,
      bbox: clampBBox(getRegionBBox(r)),
      label: r.label?.trim() ? r.label.trim() : null,
      role: r.role || 'recipe',
    }));
    onCreateSplitProposals(finalized);
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={`Split Multi-Recipe Page (${cardId})`}
      maxWidth="4xl"
      footer={
        <div className="flex items-center justify-between w-full">
          <span className="text-xs text-slate-500 dark:text-slate-400">
            Splits this page into <strong>{regions.length}</strong> separate HITL proposals for independent extraction.
          </span>
          <div className="flex items-center gap-2.5">
            <Button variant="secondary" size="sm" onClick={onClose}>
              Cancel
            </Button>
            <Button
              variant="primary"
              size="md"
              onClick={handleSubmit}
              disabled={!isValid}
              leftIcon={<Scissors className="w-4 h-4" />}
            >
              Create Split Proposals ({regions.length})
            </Button>
          </div>
        </div>
      }
    >
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5" data-testid="multi-recipe-split-modal">
        {/* Left: Card Preview with Bounding-Box Overlays */}
        <div className="lg:col-span-6 flex flex-col gap-2">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <span className="font-semibold text-slate-700 dark:text-slate-200">
              Page Preview &amp; Region Overlays
            </span>
            <span>Click an overlay or adjust sliders</span>
          </div>

          <div className="relative min-h-[360px] max-h-[58vh] bg-slate-100 dark:bg-slate-950 rounded-xl border border-slate-200 dark:border-slate-800 flex items-center justify-center p-3 overflow-hidden">
            {imageUrl ? (
              <div className="relative inline-block max-w-full max-h-[52vh]">
                <img
                  src={imageUrl}
                  alt={`Multi-recipe scan ${cardId}`}
                  className="block max-w-full max-h-[52vh] object-contain rounded select-none"
                />
                {regions.map((region, idx) => {
                  const [ymin, xmin, ymax, xmax] = getRegionBBox(region);
                  const palette = REGION_PALETTE[idx % REGION_PALETTE.length];
                  const isActive = idx === activeIndex;
                  return (
                    <div
                      key={region.region_id}
                      data-testid={`region-overlay-${idx}`}
                      onClick={() => setActiveIndex(idx)}
                      style={{
                        top: `${ymin * 100}%`,
                        left: `${xmin * 100}%`,
                        height: `${Math.max(0, ymax - ymin) * 100}%`,
                        width: `${Math.max(0, xmax - xmin) * 100}%`,
                      }}
                      className={`absolute border-2 cursor-pointer transition-colors ${palette.border} ${
                        isActive ? `${palette.activeBg} ring-2 ring-white/80 z-20` : `${palette.bg} z-10`
                      }`}
                    >
                      <span
                        className={`inline-block px-1.5 py-0.5 text-[10px] font-bold rounded-br shadow-xs ${palette.badge}`}
                      >
                        R{idx + 1}{region.label ? `: ${region.label}` : ''}
                      </span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="flex flex-col items-center gap-2 text-slate-400">
                <ImageOff className="w-8 h-8" />
                <span className="text-xs">No card image available</span>
              </div>
            )}
          </div>
        </div>

        {/* Right: Quick Presets & Region Editors */}
        <div className="lg:col-span-6 flex flex-col gap-4">
          {/* Quick Layout Presets */}
          <div className="p-3 bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 rounded-xl flex flex-col gap-2">
            <span className="text-xs font-semibold text-slate-700 dark:text-slate-200">
              Quick Presets
            </span>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                leftIcon={<Rows2 className="w-3.5 h-3.5" />}
                onClick={() =>
                  handleApplyPreset([
                    [0, 0, 0.5, 1],
                    [0.5, 0, 1, 1],
                  ])
                }
              >
                Top / Bottom Half
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                leftIcon={<Columns2 className="w-3.5 h-3.5" />}
                onClick={() =>
                  handleApplyPreset([
                    [0, 0, 1, 0.5],
                    [0, 0.5, 1, 1],
                  ])
                }
              >
                Left / Right Columns
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                leftIcon={<Rows3 className="w-3.5 h-3.5" />}
                onClick={() =>
                  handleApplyPreset([
                    [0, 0, 0.33, 1],
                    [0.33, 0, 0.67, 1],
                    [0.67, 0, 1, 1],
                  ])
                }
              >
                3 Stacked Recipes
              </Button>
            </div>
          </div>

          {/* Region Cards Header + Add Button */}
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-700 dark:text-slate-200">
              Recipe Regions ({regions.length})
            </span>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              leftIcon={<Plus className="w-3.5 h-3.5" />}
              onClick={handleAddRegion}
            >
              Add Region
            </Button>
          </div>

          {/* Region Controls List */}
          <div className="flex flex-col gap-3 max-h-[42vh] overflow-y-auto pr-1">
            {regions.map((region, idx) => {
              const [ymin, xmin, ymax, xmax] = getRegionBBox(region);
              const palette = REGION_PALETTE[idx % REGION_PALETTE.length];
              const isActive = idx === activeIndex;

              const bounds: {
                key: 'ymin' | 'xmin' | 'ymax' | 'xmax';
                label: string;
                coordIdx: 0 | 1 | 2 | 3;
                val: number;
              }[] = [
                { key: 'ymin', label: 'Top (ymin)', coordIdx: 0, val: Math.round(ymin * 100) },
                { key: 'ymax', label: 'Bottom (ymax)', coordIdx: 2, val: Math.round(ymax * 100) },
                { key: 'xmin', label: 'Left (xmin)', coordIdx: 1, val: Math.round(xmin * 100) },
                { key: 'xmax', label: 'Right (xmax)', coordIdx: 3, val: Math.round(xmax * 100) },
              ];

              return (
                <div
                  key={region.region_id}
                  onClick={() => setActiveIndex(idx)}
                  className={`p-3 rounded-xl border transition-colors ${
                    isActive
                      ? 'border-blue-400 bg-blue-50/40 dark:bg-blue-950/20'
                      : 'border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 mb-2">
                    <div className="flex items-center gap-2">
                      <span className={`w-2.5 h-2.5 rounded-full ${palette.dot}`} />
                      <span className="text-xs font-bold text-slate-800 dark:text-slate-100">
                        Region {idx + 1}
                      </span>
                      <span className="text-[10px] font-mono text-slate-400">
                        {region.region_id}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleRemoveRegion(idx);
                      }}
                      disabled={regions.length <= 2}
                      aria-label={`Remove region ${idx + 1}`}
                      title={
                        regions.length <= 2
                          ? 'At least 2 regions are required to split'
                          : `Remove region ${idx + 1}`
                      }
                      className="p-1 rounded text-slate-400 hover:text-rose-600 dark:hover:text-rose-400 disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  {/* Recipe Label Input */}
                  <div className="mb-2.5">
                    <input
                      type="text"
                      value={region.label || ''}
                      onChange={(e) => handleLabelChange(idx, e.target.value)}
                      placeholder={`Recipe title / label for region ${idx + 1} (optional)`}
                      aria-label={`Region ${idx + 1} recipe label`}
                      className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
                    />
                  </div>

                  {/* Normalized % Sliders */}
                  <div className="grid grid-cols-2 gap-x-3 gap-y-1.5">
                    {bounds.map((b) => (
                      <label
                        key={b.key}
                        className="flex flex-col gap-0.5 text-[11px] text-slate-600 dark:text-slate-300"
                      >
                        <div className="flex items-center justify-between">
                          <span>{b.label}</span>
                          <span className="font-mono font-semibold">{b.val}%</span>
                        </div>
                        <input
                          type="range"
                          min={0}
                          max={100}
                          step={1}
                          value={b.val}
                          aria-label={`Region ${idx + 1} ${b.key} %`}
                          onChange={(e) =>
                            handleBoundChange(idx, b.coordIdx, Number(e.target.value))
                          }
                          className="w-full accent-blue-600 cursor-pointer"
                        />
                      </label>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </Modal>
  );
};
