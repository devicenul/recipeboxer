import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { ConfigPanel } from '../src/components/ingestion/ConfigPanel';
import { SessionLauncher } from '../src/components/ingestion/SessionLauncher';
import { IngestionMode, PipelineStartRequest } from '../src/types/pipeline';
import { api } from '../src/utils/api';

vi.mock('../src/utils/api', () => ({
  api: {
    startPipeline: vi.fn(),
    uploadCards: vi.fn(),
    listSessions: vi.fn().mockResolvedValue([]),
    deleteSession: vi.fn(),
    getCardImageUrl: vi.fn((id) => `/api/cards/${id}/image`),
  },
}));

describe('Wave 3: Batch Mode Toggle & Scan Order Mode Selector', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.listSessions).mockResolvedValue([]);
  });

  describe('ConfigPanel', () => {
    it('renders default unchecked batch mode toggle with helper note and unordered scan order select', () => {
      const onChange = vi.fn();
      const config: PipelineStartRequest = {
        mode: IngestionMode.PARALLEL,
        max_concurrency: 5,
      };

      render(<ConfigPanel config={config} onChange={onChange} />);

      const batchCheckbox = screen.getByRole('checkbox', {
        name: /Save 50% \(Background Batch Mode\)/i,
      }) as HTMLInputElement;
      expect(batchCheckbox).not.toBeChecked();
      expect(screen.getByText(/50% lower Gemini API cost/i)).toBeInTheDocument();
      expect(screen.getByText(/asynchronous background turnaround/i)).toBeInTheDocument();

      const scanOrderSelect = screen.getByRole('combobox', {
        name: /Scan Order Mode/i,
      }) as HTMLSelectElement;
      expect(scanOrderSelect.value).toBe('unordered');

      const options = Array.from(scanOrderSelect.options).map((o) => ({
        value: o.value,
        text: o.textContent,
      }));
      expect(options).toEqual([
        { value: 'unordered', text: 'Auto / Unordered' },
        { value: 'sequential', text: 'Sequential (Front → Back)' },
        { value: 'split_stack', text: 'Split Stack (All Fronts, then Backs)' },
        { value: 'split_stack_reversed', text: 'Split Stack Reversed (Flip Stack)' },
      ]);
    });

    it('toggles use_batch_api on and off', () => {
      const onChange = vi.fn();
      const { rerender } = render(
        <ConfigPanel
          config={{ mode: IngestionMode.PARALLEL, use_batch_api: false }}
          onChange={onChange}
        />
      );

      const batchCheckbox = screen.getByRole('checkbox', {
        name: /Save 50% \(Background Batch Mode\)/i,
      });
      fireEvent.click(batchCheckbox);
      expect(onChange).toHaveBeenCalledWith(
        expect.objectContaining({ use_batch_api: true })
      );

      rerender(
        <ConfigPanel
          config={{ mode: IngestionMode.PARALLEL, use_batch_api: true }}
          onChange={onChange}
        />
      );
      expect(batchCheckbox).toBeChecked();

      fireEvent.click(batchCheckbox);
      expect(onChange).toHaveBeenCalledWith(
        expect.objectContaining({ use_batch_api: false })
      );
    });

    it('selects each scan_order_mode option', () => {
      const onChange = vi.fn();
      render(
        <ConfigPanel
          config={{ mode: IngestionMode.PARALLEL, scan_order_mode: 'unordered' }}
          onChange={onChange}
        />
      );

      const scanOrderSelect = screen.getByRole('combobox', {
        name: /Scan Order Mode/i,
      });

      for (const mode of ['sequential', 'split_stack', 'split_stack_reversed', 'unordered'] as const) {
        fireEvent.change(scanOrderSelect, { target: { value: mode } });
        expect(onChange).toHaveBeenCalledWith(
          expect.objectContaining({ scan_order_mode: mode })
        );
      }
    });
  });

  describe('SessionLauncher payload wiring', () => {
    it('submits default use_batch_api=false and scan_order_mode=unordered on folder launch', async () => {
      const onStarted = vi.fn();
      vi.mocked(api.startPipeline).mockResolvedValueOnce({
        session_id: 'sess_default_1',
        status: 'SCANNING',
        total_scans_found: 4,
        mode: 'parallel',
        message: 'Started',
      });

      render(<SessionLauncher onSessionStarted={onStarted} />);

      const folderInput = screen.getByLabelText(/Local Scans Directory Path/i);
      fireEvent.change(folderInput, { target: { value: '/scans/box1' } });

      fireEvent.click(screen.getByRole('button', { name: /Launch Digitization Pipeline/i }));

      await waitFor(() => {
        expect(api.startPipeline).toHaveBeenCalledWith(
          expect.objectContaining({
            scans_dir: '/scans/box1',
            use_batch_api: false,
            scan_order_mode: 'unordered',
          })
        );
        expect(onStarted).toHaveBeenCalledWith('sess_default_1');
      });
    });

    it('submits updated use_batch_api and scan_order_mode on folder launch', async () => {
      const onStarted = vi.fn();
      vi.mocked(api.startPipeline).mockResolvedValueOnce({
        session_id: 'sess_batch_2',
        status: 'SCANNING',
        total_scans_found: 8,
        mode: 'parallel',
        message: 'Started',
      });

      render(<SessionLauncher onSessionStarted={onStarted} />);

      const folderInput = screen.getByLabelText(/Local Scans Directory Path/i);
      fireEvent.change(folderInput, { target: { value: '/scans/box2' } });

      fireEvent.click(
        screen.getByRole('checkbox', { name: /Save 50% \(Background Batch Mode\)/i })
      );
      fireEvent.change(
        screen.getByRole('combobox', { name: /Scan Order Mode/i }),
        { target: { value: 'split_stack_reversed' } }
      );

      fireEvent.click(screen.getByRole('button', { name: /Launch Digitization Pipeline/i }));

      await waitFor(() => {
        expect(api.startPipeline).toHaveBeenCalledWith(
          expect.objectContaining({
            scans_dir: '/scans/box2',
            use_batch_api: true,
            scan_order_mode: 'split_stack_reversed',
          })
        );
        expect(onStarted).toHaveBeenCalledWith('sess_batch_2');
      });
    });

    it('wires use_batch_api and scan_order_mode into multipart FormData on file upload', async () => {
      const onStarted = vi.fn();
      vi.mocked(api.uploadCards).mockResolvedValueOnce({
        session_id: 'sess_upload_batch_3',
        card_ids: ['card_1'],
        count: 1,
      });

      render(<SessionLauncher onSessionStarted={onStarted} />);

      fireEvent.click(screen.getByRole('button', { name: /Direct File Upload/i }));

      fireEvent.click(
        screen.getByRole('checkbox', { name: /Save 50% \(Background Batch Mode\)/i })
      );
      fireEvent.change(
        screen.getByRole('combobox', { name: /Scan Order Mode/i }),
        { target: { value: 'sequential' } }
      );

      const file = new File(['fake image'], 'card1.jpg', { type: 'image/jpeg' });
      const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
      expect(fileInput).not.toBeNull();
      fireEvent.change(fileInput, { target: { files: [file] } });

      fireEvent.click(screen.getByRole('button', { name: /Launch Digitization Pipeline/i }));

      await waitFor(() => {
        expect(api.uploadCards).toHaveBeenCalledTimes(1);
        const formDataArg = vi.mocked(api.uploadCards).mock.calls[0][0] as FormData;
        expect(formDataArg.get('use_batch_api')).toBe('true');
        expect(formDataArg.get('scan_order_mode')).toBe('sequential');
        expect(onStarted).toHaveBeenCalledWith('sess_upload_batch_3');
      });
    });
  });
});
