import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { CandidateDrawer } from '../src/components/hitl/CandidateDrawer';
import { HitlWorkspace } from '../src/components/hitl/HitlWorkspace';
import {
  CardMembershipInfo,
  CorrelationCandidate,
  CorrelationProposal,
} from '../src/types/hitl';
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

describe('Phase 1 Wave 1: HITL UX Upgrades', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe('1. Click-to-Zoom CandidateCompareModal', () => {
    const candidates: CorrelationCandidate[] = [
      {
        candidate_card_id: 'cand_01.jpg',
        candidate_image_path: 'http://test/cand_01.jpg',
        score: 0.91,
        heuristic_score: 0.85,
        semantic_score: 0.94,
        composite_score: 0.91,
        reasoning_snippet: 'Matching cursive blue ink',
      },
      {
        candidate_card_id: 'cand_02.jpg',
        candidate_image_path: 'http://test/cand_02.jpg',
        score: 0.72,
        heuristic_score: 0.70,
        semantic_score: 0.73,
        composite_score: 0.72,
        reasoning_snippet: 'Similar ruled index card',
      },
    ];

    it('opens modal on thumbnail click, navigates Prev/Next, zooms, triggers actions, and closes on Esc', () => {
      const onSelect = vi.fn();
      const onAttach = vi.fn();
      const onCloseDrawer = vi.fn();

      render(
        <CandidateDrawer
          isOpen={true}
          onClose={onCloseDrawer}
          selectedCardId="anchor_01.jpg"
          anchorImageUrl="http://test/anchor_01.jpg"
          candidates={candidates}
          currentBackCardId={null}
          groupedCardIds={['anchor_01.jpg']}
          onSelectCandidateAsBack={onSelect}
          onAttachCandidateToGroup={onAttach}
        />
      );

      // Click thumbnail of first candidate
      fireEvent.click(screen.getByRole('button', { name: /Compare cand_01\.jpg side-by-side/i }));

      const modal = screen.getByTestId('candidate-compare-modal');
      expect(modal).toBeInTheDocument();
      expect(screen.getByText('ANCHOR CARD')).toBeInTheDocument();
      expect(screen.getByText('CANDIDATE 1 OF 2')).toBeInTheDocument();
      expect(screen.getByText('Candidate 1 / 2')).toBeInTheDocument();

      // Zoom In control from useImageViewer + VisualToolbar
      expect(screen.getByText('100%')).toBeInTheDocument();
      fireEvent.click(screen.getByTitle('Zoom In (+25%)'));
      expect(screen.getByText('125%')).toBeInTheDocument();

      // Prev disabled on first candidate; Next advances to second
      const prevBtn = screen.getByRole('button', { name: 'Previous candidate' });
      const nextBtn = screen.getByRole('button', { name: 'Next candidate' });
      expect(prevBtn).toBeDisabled();
      expect(nextBtn).toBeEnabled();

      fireEvent.click(nextBtn);
      expect(screen.getByText('CANDIDATE 2 OF 2')).toBeInTheDocument();
      expect(screen.getByText('Candidate 2 / 2')).toBeInTheDocument();
      expect(prevBtn).toBeEnabled();
      expect(nextBtn).toBeDisabled();

      // Direct action buttons inside compare modal apply to active candidate (cand_02.jpg)
      const modalSelectBtns = screen.getAllByRole('button', { name: /^Select as Next Part$/i });
      fireEvent.click(modalSelectBtns[modalSelectBtns.length - 1]);
      expect(onSelect).toHaveBeenCalledWith('cand_02.jpg');

      const attachToGroupBtn = screen.getByRole('button', { name: /^Attach to Group$/i });
      fireEvent.click(attachToGroupBtn);
      expect(onAttach).toHaveBeenCalledWith('cand_02.jpg');

      // Esc closes compare modal without closing the drawer
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(screen.queryByTestId('candidate-compare-modal')).not.toBeInTheDocument();
      expect(onCloseDrawer).not.toHaveBeenCalled();
      expect(screen.getByText('Candidate Correlation Drawer')).toBeInTheDocument();
    });

    it('opens modal directly at clicked candidate via zoom icon button', () => {
      render(
        <CandidateDrawer
          isOpen={true}
          onClose={vi.fn()}
          selectedCardId="anchor_01.jpg"
          candidates={candidates}
          onSelectCandidateAsBack={vi.fn()}
          onAttachCandidateToGroup={vi.fn()}
        />
      );

      fireEvent.click(screen.getByRole('button', { name: 'Zoom compare cand_02.jpg' }));
      expect(screen.getByTestId('candidate-compare-modal')).toBeInTheDocument();
      expect(screen.getByText('CANDIDATE 2 OF 2')).toBeInTheDocument();
    });
  });

  describe('2. Candidate Picker Default Filtering & Toggles', () => {
    const mixedCandidates: CorrelationCandidate[] = [
      {
        candidate_card_id: 'cand_unpaired.jpg',
        score: 0.85,
        heuristic_score: 0.80,
        semantic_score: 0.88,
        composite_score: 0.85,
      },
      {
        candidate_card_id: 'cand_other_group.jpg',
        score: 0.80,
        heuristic_score: 0.78,
        semantic_score: 0.82,
        composite_score: 0.80,
        current_proposal_id: 'prop_04',
        current_group_size: 2,
      },
      {
        candidate_card_id: 'cand_approved.jpg',
        score: 0.75,
        heuristic_score: 0.70,
        semantic_score: 0.77,
        composite_score: 0.75,
      },
      {
        candidate_card_id: 'cand_rejected.jpg',
        score: 0.60,
        heuristic_score: 0.55,
        semantic_score: 0.62,
        composite_score: 0.60,
      },
    ];

    const membershipMap: Record<string, CardMembershipInfo> = {
      'cand_unpaired.jpg': {
        proposalId: 'prop_02',
        proposalIndex: 2,
        groupSize: 1,
        status: 'unpaired',
        isCurrentGroup: false,
      },
      'cand_other_group.jpg': {
        proposalId: 'prop_04',
        proposalIndex: 4,
        groupSize: 2,
        status: 'grouped',
        isCurrentGroup: false,
      },
      'cand_approved.jpg': {
        proposalId: 'prop_01',
        proposalIndex: 1,
        groupSize: 2,
        status: 'approved',
        isCurrentGroup: false,
      },
      'cand_rejected.jpg': {
        proposalId: 'prop_03',
        proposalIndex: 3,
        groupSize: 1,
        status: 'rejected',
        isCurrentGroup: false,
      },
    };

    it('hides multi-card grouped, approved, and rejected cards by default while keeping standalones visible, and toggles reveal badges', () => {
      render(
        <CandidateDrawer
          isOpen={true}
          onClose={vi.fn()}
          selectedCardId="anchor_01.jpg"
          currentProposalId="prop_05"
          candidates={mixedCandidates}
          cardMembershipMap={membershipMap}
          onSelectCandidateAsBack={vi.fn()}
          onAttachCandidateToGroup={vi.fn()}
        />
      );

      // Standalone unpaired card is visible by default
      expect(screen.getByText('cand_unpaired.jpg')).toBeInTheDocument();
      // Other multi-card grouped, approved, and rejected cards are hidden by default
      expect(screen.queryByText('cand_other_group.jpg')).not.toBeInTheDocument();
      expect(screen.queryByText('cand_approved.jpg')).not.toBeInTheDocument();
      expect(screen.queryByText('cand_rejected.jpg')).not.toBeInTheDocument();

      // Header toggles show exact counts
      const groupedToggle = screen.getByRole('button', { name: /Show already grouped \(2\)/i });
      const rejectedToggle = screen.getByRole('button', { name: /Show rejected \(1\)/i });

      // Toggle "Show already grouped (2)"
      fireEvent.click(groupedToggle);
      expect(screen.getByText('cand_other_group.jpg')).toBeInTheDocument();
      expect(screen.getByText('cand_approved.jpg')).toBeInTheDocument();
      expect(screen.getByText('In Group #4 (2 cards)')).toBeInTheDocument();
      expect(screen.getByText('Approved')).toBeInTheDocument();
      expect(screen.queryByText('cand_rejected.jpg')).not.toBeInTheDocument();

      // Toggle "Show rejected (1)"
      fireEvent.click(rejectedToggle);
      expect(screen.getByText('cand_rejected.jpg')).toBeInTheDocument();
      expect(screen.getByText('Rejected')).toBeInTheDocument();
    });
  });

  describe('3. Likely Non-Recipe Footer UI & LIKELY_REJECT Queue Handling', () => {
    it('demotes likely_reject candidates into collapsible footer in CandidateDrawer while keeping them attachable', () => {
      const onAttach = vi.fn();
      const candidates: CorrelationCandidate[] = [
        {
          candidate_card_id: 'cand_recipe.jpg',
          score: 0.88,
          heuristic_score: 0.85,
          semantic_score: 0.90,
          composite_score: 0.88,
        },
        {
          candidate_card_id: 'cand_blank.jpg',
          score: 0.12,
          heuristic_score: 0.10,
          semantic_score: 0.14,
          composite_score: 0.12,
          likely_reject: true,
          content_category: 'blank',
        },
      ];

      render(
        <CandidateDrawer
          isOpen={true}
          onClose={vi.fn()}
          selectedCardId="anchor.jpg"
          candidates={candidates}
          onSelectCandidateAsBack={vi.fn()}
          onAttachCandidateToGroup={onAttach}
        />
      );

      // Normal candidate visible, likely_reject collapsed in footer
      expect(screen.getByText('cand_recipe.jpg')).toBeInTheDocument();
      expect(screen.queryByText('cand_blank.jpg')).not.toBeInTheDocument();

      const footerToggle = screen.getByRole('button', { name: /Likely Non-Recipe \/ Blank \(1\)/i });
      expect(footerToggle).toHaveAttribute('aria-expanded', 'false');

      // Expand collapsible footer
      fireEvent.click(footerToggle);
      expect(footerToggle).toHaveAttribute('aria-expanded', 'true');
      expect(screen.getByText('cand_blank.jpg')).toBeInTheDocument();
      expect(screen.getByText('blank')).toBeInTheDocument();

      // Still manually attachable
      const attachBtns = screen.getAllByRole('button', { name: /^Attach$/i });
      fireEvent.click(attachBtns[1]);
      expect(onAttach).toHaveBeenCalledWith('cand_blank.jpg');
    });

    it('renders LIKELY_REJECT badge and supports bulk-reject in HitlWorkspace', async () => {
      const proposals: CorrelationProposal[] = [
        {
          proposal_id: 'prop_blank_1',
          ordered_card_ids: ['blank_01.jpg'],
          heuristic_score: 0.05,
          semantic_score: 0.02,
          confidence: 0.05,
          is_standalone: true,
          recommended_action: 'LIKELY_REJECT',
          continuity_explanation: 'Blank card scan',
        },
        {
          proposal_id: 'prop_recipe_2',
          ordered_card_ids: ['recipe_front.jpg', 'recipe_back.jpg'],
          heuristic_score: 0.90,
          semantic_score: 0.94,
          confidence: 0.92,
          is_standalone: false,
          recommended_action: 'PAIR',
        },
        {
          proposal_id: 'prop_ad_3',
          ordered_card_ids: ['ad_03.jpg'],
          heuristic_score: 0.10,
          semantic_score: 0.05,
          confidence: 0.08,
          is_standalone: true,
          recommended_action: 'LIKELY_REJECT',
        },
      ];

      vi.mocked(api.getHitlPending).mockResolvedValueOnce({
        session_id: 'sess_likely_reject',
        status: 'HITL_PENDING',
        proposals,
        unassigned_cards: [],
        total_proposals: 3,
        total_unassigned: 0,
      });
      vi.mocked(api.approveHitl).mockResolvedValueOnce({
        session_id: 'sess_likely_reject',
        status: 'APPROVED',
        approved_count: 1,
        rejected_count: 2,
        message: 'OK',
      });

      const onCompleted = vi.fn();
      render(<HitlWorkspace sessionId="sess_likely_reject" onApprovalsCompleted={onCompleted} />);

      await waitFor(() => {
        expect(screen.getByText('Proposal 1 of 3')).toBeInTheDocument();
      });

      // Badge and banner on RapidQueueCard for LIKELY_REJECT proposal
      expect(screen.getByText('Likely Non-Recipe')).toBeInTheDocument();
      expect(screen.getByText(/Suggested Reject:/i)).toBeInTheDocument();

      // Bulk-reject all 2 LIKELY_REJECT proposals
      const bulkRejectBtn = screen.getByRole('button', {
        name: /Reject All Likely Non-Recipe \(2\)/i,
      });
      fireEvent.click(bulkRejectBtn);

      // Only the valid recipe proposal remains
      await waitFor(() => {
        expect(screen.getByText('Proposal 1 of 1')).toBeInTheDocument();
        expect(screen.getByText('recipe_front.jpg')).toBeInTheDocument();
      });

      // Approve the remaining proposal and submit
      fireEvent.click(screen.getByRole('button', { name: /Approve/i }));
      await waitFor(() => {
        expect(screen.getByText('All Proposals Reviewed!')).toBeInTheDocument();
      });

      fireEvent.click(screen.getByRole('button', { name: /Submit & Start Transcription/i }));
      await waitFor(() => {
        expect(api.approveHitl).toHaveBeenCalledWith({
          session_id: 'sess_likely_reject',
          approvals: [
            expect.objectContaining({
              proposal_id: 'prop_recipe_2',
              ordered_card_ids: ['recipe_front.jpg', 'recipe_back.jpg'],
            }),
          ],
          rejected_card_ids: ['blank_01.jpg', 'ad_03.jpg'],
          continue_pipeline: true,
        });
        expect(onCompleted).toHaveBeenCalled();
      });
    });
  });

  describe('4. Auto-Detach Duplicate-Card Fix on Reassign in HitlWorkspace', () => {
    it('detaches a candidate from its source proposal when attached or selected as next part in another proposal', async () => {
      const proposals: CorrelationProposal[] = [
        {
          proposal_id: 'prop_1',
          ordered_card_ids: ['card_a.jpg'],
          heuristic_score: 0.5,
          semantic_score: 0.5,
          confidence: 0.5,
          is_standalone: true,
          recommended_action: 'STANDALONE',
        },
        {
          proposal_id: 'prop_2',
          ordered_card_ids: ['card_b.jpg', 'card_c.jpg'],
          heuristic_score: 0.85,
          semantic_score: 0.85,
          confidence: 0.85,
          is_standalone: false,
          recommended_action: 'PAIR',
        },
      ];

      vi.mocked(api.getHitlPending).mockResolvedValueOnce({
        session_id: 'sess_detach',
        status: 'HITL_PENDING',
        proposals,
        unassigned_cards: [],
        total_proposals: 2,
        total_unassigned: 0,
      });
      vi.mocked(api.getHitlCandidates).mockResolvedValueOnce({
        session_id: 'sess_detach',
        card_id: 'card_a.jpg',
        candidates: [
          {
            candidate_card_id: 'card_b.jpg',
            score: 0.90,
            heuristic_score: 0.88,
            semantic_score: 0.92,
            composite_score: 0.90,
            current_proposal_id: 'prop_2',
            current_group_size: 2,
          },
        ],
        total_candidates: 1,
      });
      vi.mocked(api.approveHitl).mockResolvedValueOnce({
        session_id: 'sess_detach',
        status: 'APPROVED',
        approved_count: 2,
        rejected_count: 0,
        message: 'OK',
      });

      const onCompleted = vi.fn();
      render(<HitlWorkspace sessionId="sess_detach" onApprovalsCompleted={onCompleted} />);

      await waitFor(() => {
        expect(screen.getByText('Proposal 1 of 2')).toBeInTheDocument();
      });

      // Open Candidate Drawer on prop_1
      fireEvent.click(screen.getByRole('button', { name: /Candidates/i }));

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Show already grouped \(1\)/i })).toBeInTheDocument();
      });

      // Reveal card_b.jpg (which belongs to prop_2) and select it as next part of prop_1
      fireEvent.click(screen.getByRole('button', { name: /Show already grouped \(1\)/i }));
      expect(screen.getByText('In Group #2 (2 cards)')).toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: /Select as Next Part/i }));

      // Close drawer and approve prop_1 (now ['card_a.jpg', 'card_b.jpg'])
      fireEvent.click(screen.getByRole('button', { name: /Close drawer/i }));
      fireEvent.click(screen.getByRole('button', { name: /Approve/i }));

      // prop_2 must now only contain card_c.jpg (card_b.jpg was cleanly detached)
      await waitFor(() => {
        expect(screen.getByText('Proposal 2 of 2')).toBeInTheDocument();
        expect(screen.getByText('card_c.jpg')).toBeInTheDocument();
        expect(screen.queryByText('card_b.jpg')).not.toBeInTheDocument();
      });

      // Approve prop_2 and submit
      fireEvent.click(screen.getByRole('button', { name: /Approve/i }));
      await waitFor(() => {
        expect(screen.getByText('All Proposals Reviewed!')).toBeInTheDocument();
      });

      fireEvent.click(screen.getByRole('button', { name: /Submit & Start Transcription/i }));
      await waitFor(() => {
        expect(api.approveHitl).toHaveBeenCalledTimes(1);
        const payload = vi.mocked(api.approveHitl).mock.calls[0][0];
        expect(payload.approvals[0].ordered_card_ids).toEqual(['card_a.jpg', 'card_b.jpg']);
        expect(payload.approvals[1].ordered_card_ids).toEqual(['card_c.jpg']);
        // Verify card_b.jpg appears in exactly one approved recipe
        const allApprovedCards = payload.approvals.flatMap((a) => a.ordered_card_ids);
        expect(allApprovedCards.filter((id) => id === 'card_b.jpg')).toHaveLength(1);
      });
    });

    it('detaches a card from an already-approved earlier proposal when reassigned later', async () => {
      const proposals: CorrelationProposal[] = [
        {
          proposal_id: 'prop_1',
          ordered_card_ids: ['card_1.jpg', 'card_2.jpg'],
          heuristic_score: 0.85,
          semantic_score: 0.85,
          confidence: 0.85,
          is_standalone: false,
          recommended_action: 'PAIR',
        },
        {
          proposal_id: 'prop_2',
          ordered_card_ids: ['card_3.jpg'],
          heuristic_score: 0.6,
          semantic_score: 0.6,
          confidence: 0.6,
          is_standalone: true,
          recommended_action: 'STANDALONE',
        },
      ];

      vi.mocked(api.getHitlPending).mockResolvedValueOnce({
        session_id: 'sess_detach_approved',
        status: 'HITL_PENDING',
        proposals,
        unassigned_cards: [],
        total_proposals: 2,
        total_unassigned: 0,
      });
      vi.mocked(api.getHitlCandidates).mockResolvedValueOnce({
        session_id: 'sess_detach_approved',
        card_id: 'card_3.jpg',
        candidates: [
          {
            candidate_card_id: 'card_2.jpg',
            score: 0.91,
            heuristic_score: 0.90,
            semantic_score: 0.92,
            composite_score: 0.91,
          },
        ],
        total_candidates: 1,
      });
      vi.mocked(api.approveHitl).mockResolvedValueOnce({
        session_id: 'sess_detach_approved',
        status: 'APPROVED',
        approved_count: 2,
        rejected_count: 0,
        message: 'OK',
      });

      render(<HitlWorkspace sessionId="sess_detach_approved" onApprovalsCompleted={vi.fn()} />);

      await waitFor(() => {
        expect(screen.getByText('Proposal 1 of 2')).toBeInTheDocument();
      });

      // Approve Proposal 1 first
      fireEvent.click(screen.getByRole('button', { name: /Approve/i }));

      await waitFor(() => {
        expect(screen.getByText('Proposal 2 of 2')).toBeInTheDocument();
      });

      // Open drawer on Proposal 2, reveal already-approved card_2.jpg, and attach it
      fireEvent.click(screen.getByRole('button', { name: /Candidates/i }));
      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Show already grouped \(1\)/i })).toBeInTheDocument();
      });
      fireEvent.click(screen.getByRole('button', { name: /Show already grouped \(1\)/i }));
      expect(screen.getByText('Approved')).toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: /^Attach$/i }));
      fireEvent.click(screen.getByRole('button', { name: /Close drawer/i }));
      fireEvent.click(screen.getByRole('button', { name: /Approve/i }));

      await waitFor(() => {
        expect(screen.getByText('All Proposals Reviewed!')).toBeInTheDocument();
      });

      fireEvent.click(screen.getByRole('button', { name: /Submit & Start Transcription/i }));
      await waitFor(() => {
        const payload = vi.mocked(api.approveHitl).mock.calls[0][0];
        expect(payload.approvals).toEqual([
          expect.objectContaining({
            proposal_id: 'prop_1',
            ordered_card_ids: ['card_1.jpg'],
            is_standalone: true,
          }),
          expect.objectContaining({
            proposal_id: 'prop_2',
            ordered_card_ids: ['card_3.jpg', 'card_2.jpg'],
          }),
        ]);
      });
    });
  });
});
