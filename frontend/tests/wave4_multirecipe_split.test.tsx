import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { RapidQueueCard } from '../src/components/hitl/RapidQueueCard';
import { MultiRecipeSplitModal } from '../src/components/hitl/MultiRecipeSplitModal';
import { HitlWorkspace } from '../src/components/hitl/HitlWorkspace';
import { CorrelationProposal } from '../src/types/hitl';
import { api } from '../src/utils/api';

vi.mock('../src/utils/api', () => ({
  api: {
    getHitlPending: vi.fn(),
    getHitlCandidates: vi.fn(),
    approveHitl: vi.fn(),
    recordDecision: vi.fn(),
    resumeSession: vi.fn(),
    getCardImageUrl: vi.fn((id: string, sid?: string) =>
      sid ? `/api/cards/${id}/image?session_id=${sid}` : `/api/cards/${id}/image`
    ),
  },
}));

describe('Phase 1 Wave 4: Multi-Recipe Page Split UI', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe('1. RapidQueueCard badge and Split Page button', () => {
    const baseProposal: CorrelationProposal = {
      proposal_id: 'prop_multi_01',
      ordered_card_ids: ['book_page_01.jpg'],
      front_card_id: 'book_page_01.jpg',
      back_card_id: null,
      heuristic_score: 0.75,
      semantic_score: 0.88,
      confidence: 0.84,
      is_standalone: true,
      recommended_action: 'STANDALONE',
      contains_multiple_recipes: true,
      recipe_count_estimate: 2,
      visible_titles: ['Lemon Bars', 'Brown Butter Blondies'],
    };

    it('renders Multi-Recipe Page badge when contains_multiple_recipes is true and fires onSplitMultiRecipePage', () => {
      const onSplit = vi.fn();
      render(
        <RapidQueueCard
          proposal={baseProposal}
          currentIndex={0}
          totalProposals={1}
          sessionId="sess_w4"
          onApprove={vi.fn()}
          onStandalone={vi.fn()}
          onReverse={vi.fn()}
          onReject={vi.fn()}
          onToggleDrawer={vi.fn()}
          onSplitMultiRecipePage={onSplit}
        />
      );

      const badge = screen.getByRole('status', { name: /Multi-Recipe Page/i });
      expect(badge).toBeInTheDocument();
      expect(badge).toHaveTextContent(/Multi-Recipe Page/i);
      expect(badge).toHaveTextContent('(2)');

      const splitBtn = screen.getByRole('button', { name: /Split Page/i });
      fireEvent.click(splitBtn);
      expect(onSplit).toHaveBeenCalledTimes(1);
    });

    it('does not render Multi-Recipe Page badge when contains_multiple_recipes is false, while still allowing manual Split Page', () => {
      const onSplit = vi.fn();
      render(
        <RapidQueueCard
          proposal={{ ...baseProposal, contains_multiple_recipes: false, recipe_count_estimate: 1 }}
          currentIndex={0}
          totalProposals={1}
          sessionId="sess_w4"
          onApprove={vi.fn()}
          onStandalone={vi.fn()}
          onReverse={vi.fn()}
          onReject={vi.fn()}
          onToggleDrawer={vi.fn()}
          onSplitMultiRecipePage={onSplit}
        />
      );

      expect(screen.queryByRole('status', { name: /Multi-Recipe Page/i })).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Split Page/i })).toBeInTheDocument();
    });
  });

  describe('2. MultiRecipeSplitModal presets, bounds, labels, and region list', () => {
    it('supports presets, adding/removing regions, editing labels & normalized bounds, and returning CardRegions', () => {
      const onCreate = vi.fn();
      const onClose = vi.fn();

      render(
        <MultiRecipeSplitModal
          isOpen={true}
          onClose={onClose}
          cardId="cookbook_07.jpg"
          imageUrl="/api/cards/cookbook_07.jpg/image"
          initialTitles={['Apple Crisp', 'Pear Tart']}
          recipeCountEstimate={2}
          onCreateSplitProposals={onCreate}
        />
      );

      expect(screen.getByTestId('multi-recipe-split-modal')).toBeInTheDocument();
      expect(screen.getByTestId('region-overlay-0')).toBeInTheDocument();
      expect(screen.getByTestId('region-overlay-1')).toBeInTheDocument();

      // Switch to Left / Right Columns preset
      fireEvent.click(screen.getByRole('button', { name: /Left \/ Right Columns/i }));
      const overlay0 = screen.getByTestId('region-overlay-0');
      const overlay1 = screen.getByTestId('region-overlay-1');
      expect(overlay0).toHaveStyle({ top: '0%', left: '0%', width: '50%', height: '100%' });
      expect(overlay1).toHaveStyle({ top: '0%', left: '50%', width: '50%', height: '100%' });

      // Switch back to Top / Bottom Half preset
      fireEvent.click(screen.getByRole('button', { name: /Top \/ Bottom Half/i }));
      expect(screen.getByTestId('region-overlay-0')).toHaveStyle({
        top: '0%',
        left: '0%',
        width: '100%',
        height: '50%',
      });

      // Add a 3rd region
      fireEvent.click(screen.getByRole('button', { name: /Add Region/i }));
      expect(screen.getByTestId('region-overlay-2')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Create Split Proposals \(3\)/i })).toBeInTheDocument();

      // Edit label and ymin/xmax bounds for region 3
      const label3Input = screen.getByLabelText('Region 3 recipe label');
      fireEvent.change(label3Input, { target: { value: 'Spiced Cider' } });
      fireEvent.change(screen.getByLabelText('Region 3 ymin %'), { target: { value: '60' } });
      fireEvent.change(screen.getByLabelText('Region 3 ymax %'), { target: { value: '95' } });

      // Remove region 2 and verify minimum 2 regions still enforced
      fireEvent.click(screen.getByRole('button', { name: 'Remove region 2' }));
      expect(screen.getByRole('button', { name: /Create Split Proposals \(2\)/i })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Remove region 1' })).toBeDisabled();

      // Submit
      fireEvent.click(screen.getByRole('button', { name: /Create Split Proposals \(2\)/i }));
      expect(onCreate).toHaveBeenCalledTimes(1);
      const returnedRegions = onCreate.mock.calls[0][0];
      expect(returnedRegions).toHaveLength(2);
      expect(returnedRegions[0]).toMatchObject({
        parent_card_id: 'cookbook_07.jpg',
        label: 'Apple Crisp',
        bbox: [0, 0, 0.5, 1],
      });
      expect(returnedRegions[1]).toMatchObject({
        parent_card_id: 'cookbook_07.jpg',
        label: 'Spiced Cider',
        bbox: [0.6, 0.1, 0.95, 0.9],
      });
      expect(returnedRegions[0].region_id).not.toBe(returnedRegions[1].region_id);
    });
  });

  describe('3. HitlWorkspace Split Proposal Creation & Approval Forwarding', () => {
    it('splits a multi-recipe proposal into N proposals and forwards regions on approval submission', async () => {
      const onCompleted = vi.fn();
      vi.mocked(api.getHitlPending).mockResolvedValueOnce({
        session_id: 'sess_split_w4',
        status: 'AWAITING_HITL',
        proposals: [
          {
            proposal_id: 'prop_page_1',
            ordered_card_ids: ['magazine_01.jpg'],
            front_card_id: 'magazine_01.jpg',
            back_card_id: null,
            heuristic_score: 0.8,
            semantic_score: 0.85,
            confidence: 0.83,
            is_standalone: true,
            recommended_action: 'STANDALONE',
            contains_multiple_recipes: true,
            recipe_count_estimate: 2,
            visible_titles: ['Cornbread', 'Chili'],
          },
        ],
        unassigned_cards: [],
        total_proposals: 1,
        total_unassigned: 0,
      });
      vi.mocked(api.approveHitl).mockResolvedValueOnce({
        session_id: 'sess_split_w4',
        status: 'EXTRACTING',
        approved_count: 2,
        rejected_count: 0,
        message: 'Approved',
      });

      render(<HitlWorkspace sessionId="sess_split_w4" onApprovalsCompleted={onCompleted} />);

      await waitFor(() => {
        expect(screen.getByText('Proposal 1 of 1')).toBeInTheDocument();
        expect(screen.getByRole('status', { name: /Multi-Recipe Page/i })).toBeInTheDocument();
      });

      // Open Split Modal
      fireEvent.click(screen.getByRole('button', { name: /Split Page/i }));
      expect(screen.getByTestId('multi-recipe-split-modal')).toBeInTheDocument();

      // Use Top / Bottom Half preset and create 2 split proposals
      fireEvent.click(screen.getByRole('button', { name: /Top \/ Bottom Half/i }));
      fireEvent.click(screen.getByRole('button', { name: /Create Split Proposals \(2\)/i }));

      // Modal closes and queue now has 2 proposals with distinct proposal IDs and region badges
      expect(screen.queryByTestId('multi-recipe-split-modal')).not.toBeInTheDocument();
      expect(screen.getByText('Proposal 1 of 2')).toBeInTheDocument();
      expect(screen.getByText('prop_page_1__split_1')).toBeInTheDocument();
      expect(screen.getByRole('status', { name: /Split Recipe Region/i })).toHaveTextContent('Cornbread');

      // Approve split proposal 1
      fireEvent.click(screen.getByRole('button', { name: /Approve/i }));

      expect(screen.getByText('Proposal 2 of 2')).toBeInTheDocument();
      expect(screen.getByText('prop_page_1__split_2')).toBeInTheDocument();
      expect(screen.getByRole('status', { name: /Split Recipe Region/i })).toHaveTextContent('Chili');

      // Approve split proposal 2
      fireEvent.click(screen.getByRole('button', { name: /Approve/i }));

      // Queue complete: both approvals preserved (not deduplicated away!)
      expect(screen.getByText('All Proposals Reviewed!')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: /Submit & Start Transcription/i }));

      await waitFor(() => {
        expect(api.approveHitl).toHaveBeenCalledTimes(1);
      });

      const payload = vi.mocked(api.approveHitl).mock.calls[0][0];
      expect(payload.session_id).toBe('sess_split_w4');
      expect(payload.rejected_card_ids).toEqual([]);
      expect(payload.approvals).toHaveLength(2);
      expect(payload.approvals[0]).toMatchObject({
        proposal_id: 'prop_page_1__split_1',
        ordered_card_ids: ['magazine_01.jpg'],
        is_standalone: true,
        regions: [
          {
            region_id: 'magazine_01.jpg__r1',
            parent_card_id: 'magazine_01.jpg',
            bbox: [0, 0, 0.5, 1],
            label: 'Cornbread',
          },
        ],
      });
      expect(payload.approvals[1]).toMatchObject({
        proposal_id: 'prop_page_1__split_2',
        ordered_card_ids: ['magazine_01.jpg'],
        is_standalone: true,
        regions: [
          {
            region_id: 'magazine_01.jpg__r2',
            parent_card_id: 'magazine_01.jpg',
            bbox: [0.5, 0, 1, 1],
            label: 'Chili',
          },
        ],
      });
      expect(onCompleted).toHaveBeenCalledTimes(1);
    });

    it('keeps shared parent_card_id out of rejected_card_ids when one split region is rejected and another is approved', async () => {
      vi.mocked(api.getHitlPending).mockResolvedValueOnce({
        session_id: 'sess_split_reject',
        status: 'AWAITING_HITL',
        proposals: [
          {
            proposal_id: 'prop_page_2',
            ordered_card_ids: ['magazine_02.jpg'],
            front_card_id: 'magazine_02.jpg',
            back_card_id: null,
            heuristic_score: 0.7,
            semantic_score: 0.8,
            confidence: 0.75,
            is_standalone: true,
            recommended_action: 'STANDALONE',
            contains_multiple_recipes: true,
            recipe_count_estimate: 2,
            visible_titles: ['Recipe A', 'Blank Corner'],
          },
        ],
        unassigned_cards: [],
        total_proposals: 1,
        total_unassigned: 0,
      });
      vi.mocked(api.approveHitl).mockResolvedValueOnce({
        session_id: 'sess_split_reject',
        status: 'EXTRACTING',
        approved_count: 1,
        rejected_count: 0,
        message: 'Approved',
      });

      render(<HitlWorkspace sessionId="sess_split_reject" onApprovalsCompleted={vi.fn()} />);

      await waitFor(() => {
        expect(screen.getByText('Proposal 1 of 1')).toBeInTheDocument();
      });

      fireEvent.click(screen.getByRole('button', { name: /Split Page/i }));
      fireEvent.click(screen.getByRole('button', { name: /Create Split Proposals \(2\)/i }));

      // Approve first split region, reject second split region
      fireEvent.click(screen.getByRole('button', { name: /Approve/i }));
      fireEvent.click(screen.getByRole('button', { name: /Reject/i }));

      fireEvent.click(screen.getByRole('button', { name: /Submit & Start Transcription/i }));

      await waitFor(() => {
        expect(api.approveHitl).toHaveBeenCalledTimes(1);
      });

      const payload = vi.mocked(api.approveHitl).mock.calls[0][0];
      expect(payload.approvals).toHaveLength(1);
      expect(payload.approvals[0].regions?.[0]?.label).toBe('Recipe A');
      expect(payload.rejected_card_ids).toEqual([]);
    });
  });
});
