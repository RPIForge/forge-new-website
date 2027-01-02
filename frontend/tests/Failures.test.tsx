import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import FailureLog from '../src/components/MyForge/tabs/FailureLog';
import { FailAMachineForm } from '../src/components/MyForge/tabs/FailAMachine';
import SiteDialogs from '../src/components/shared/SiteDialogs';

const api = vi.hoisted(() => ({ getAll: vi.fn(), getEvery: vi.fn(), getPublic: vi.fn() }));
vi.mock('src/apis/OmniAPI', () => ({ OmniAPI: api }));
// jsdom cannot parse the inlined image in the form's styles
vi.mock('../src/assets/img/background.svg?url', () => ({ default: 'background.svg' }));

beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class {
        observe() {}
        disconnect() {}
    });
});

afterEach(() => {
    cleanup();
    vi.resetAllMocks();
    vi.unstubAllGlobals();
});

it('asks for the newest failures first and shows what was reported', async () => {
    api.getAll.mockResolvedValue([
        {
            usage_id: 'one', user_rcsid: 'testm', machine: 'Alpha', failure_percentage: 0, error_message: 'Nozzle clog',
            noticeable_faults: ['Layer Shift', 'Filament Jam'], failed_at: '2026-12-03T18:00:00Z', time_started: '2026-12-03T17:00:00Z',
        },
        {
            usage_id: 'two', user_rcsid: 'testn', machine: 'Beta', failure_percentage: null, error_message: null,
            noticeable_faults: [], failed_at: null, time_started: null,
        },
    ]);

    render(<FailureLog />);

    const reported = await screen.findByRole('row', { name: /Alpha/ });
    expect(api.getAll).toHaveBeenCalledWith('failures', expect.objectContaining({ descending: true }));
    expect(within(reported).getByText('0%')).toBeTruthy();
    expect(within(reported).getByText('Nozzle clog')).toBeTruthy();
    expect(within(reported).getByText('Layer Shift, Filament Jam')).toBeTruthy();
    // Failures from before the form collected details have only the member and machine
    expect(within(screen.getByRole('row', { name: /Beta/ })).getAllByText('—')).toHaveLength(4);
});

it('offers only the machines a failure can be recorded for', async () => {
    const running = { in_use: true, usage_start: '2026-12-03T18:00:00Z', usage_duration: 3600 };
    api.getEvery.mockResolvedValue([{ id: 'a', name: 'Alpha' }, { id: 'b', name: 'Already Failed' }]);
    api.getPublic.mockResolvedValue({ groups: [], loners: [{ id: 'a', ...running }, { id: 'b', ...running }] });
    api.getAll.mockResolvedValue(['a']);

    render(<FailAMachineForm />);

    await waitFor(() => expect(screen.getByRole('option', { name: 'Alpha' })).toBeTruthy());
    expect(api.getAll).toHaveBeenCalledWith('failable-machines');
    expect(screen.queryByRole('option', { name: 'Already Failed' })).toBeNull();
});

it('offers no machines, and says so, when their progress cannot be loaded', async () => {
    api.getEvery.mockResolvedValue([{ id: 'a', name: 'Alpha' }]);
    api.getPublic.mockRejectedValue(new Error('offline'));
    api.getAll.mockResolvedValue(['a']);

    render(<><FailAMachineForm /><SiteDialogs /></>);

    expect(await screen.findByText(/Could not load the machines in use/)).toBeTruthy();
    expect(screen.queryByText('Alpha')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'OK' }));
});
