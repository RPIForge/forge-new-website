import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import MachineUsages from '../src/components/MyForge/tabs/MachineUsages';
import SiteDialogs from '../src/components/shared/SiteDialogs';

const api = vi.hoisted(() => ({ getAll: vi.fn(), edit: vi.fn(), delete: vi.fn() }));
const auth = vi.hoisted(() => ({ denied: [] as string[] }));
vi.mock('src/apis/OmniAPI', () => ({ OmniAPI: api }));
vi.mock('../src/components/Auth/useAuth', () => ({
    default: () => ({ hasPermission: (permission: string) => !auth.denied.includes(permission) }),
}));

const usage = {
    id: 'usage-1', user_name: 'Test Member', user_rcsid: 'testm', machine_name: 'Alpha', machine_type_name: 'Printer', semester: 'Fall 2026',
    time_started: '2026-12-03T18:00:00Z', duration: 2730, cost: '0', failed: false, is_reprint: true,
    materials: [{ resource_id: 'pla', name: 'PLA', units: 'g', amount: '12.50000', is_own_material: false }],
};

beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class {
        observe() {}
        unobserve() {}
        disconnect() {}
    });
    api.getAll.mockResolvedValue([usage]);
    api.edit.mockResolvedValue({ cost: '1.25', free_reprint: false, reprint_note: null });
    api.delete.mockResolvedValue(null);
});

afterEach(() => {
    cleanup();
    vi.resetAllMocks();
    vi.unstubAllGlobals();
    auth.denied = [];
});

const openPage = async () => {
    render(<><MachineUsages /><SiteDialogs /></>);
    await screen.findByText('Alpha');
};
const usageLoads = () => api.getAll.mock.calls.filter(([type]) => type === 'usages').length;

it('lists usages in the order they arrive, with their member and materials', async () => {
    api.getAll.mockResolvedValue([usage, { ...usage, id: 'usage-2', user_name: 'Another Member', machine_name: 'Beta', materials: [] }]);
    await openPage();
    const [, first, second] = screen.getAllByRole('row');
    expect(first.textContent).toContain('Test Member');
    expect(second.textContent).toContain('Another Member');
    expect(screen.getByText('PLA: 12.5g')).toBeTruthy();
    expect(usageLoads()).toBe(1);
});

it('unticks a reprint without touching the logged duration', async () => {
    await openPage();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByLabelText('Is this a reprint?'));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.edit).toHaveBeenCalledWith('edit', 'usage-1', { is_reprint: false }));
    await waitFor(() => expect(usageLoads()).toBe(2));
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull();
});

it('sends a new duration in seconds and explains a charged reprint', async () => {
    api.edit.mockResolvedValue({ cost: '1.25', free_reprint: false, reprint_note: 'No failed print to match.' });
    await openPage();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByLabelText('Hours'), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('No failed print to match.')).toBeTruthy();
    expect(api.edit).toHaveBeenCalledWith('edit', 'usage-1', { duration_seconds: 9900 });
    // An open notice would carry over into the next test
    fireEvent.click(screen.getByRole('button', { name: 'OK' }));
});

it('keeps the form open and shows why a save was refused', async () => {
    api.edit.mockRejectedValue({ response: { data: { detail: 'Already claimed.' } } });
    await openPage();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByLabelText('Is this a reprint?'));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Already claimed.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Save' })).toBeTruthy();
});

it('deletes only after confirming, and shows why a delete was refused', async () => {
    api.delete.mockRejectedValue({ response: { data: { detail: 'Clear the machine before deleting it.' } } });
    await openPage();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText(/Delete Test Member’s Alpha usage from/)).toBeTruthy();
    expect(api.delete).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText(/Clear the machine before deleting it/)).toBeTruthy();
    expect(api.delete).toHaveBeenCalledWith('usages', 'usage-1');
    // An open notice would carry over into the next test
    fireEvent.click(screen.getByRole('button', { name: 'OK' }));
});

it('hides edit and delete without those permissions', async () => {
    auth.denied = ['canEditMachineUsages', 'canDeleteMachineUsages'];
    await openPage();
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
});

it('keeps the form open until a save in progress finishes', async () => {
    let finish = (_: object) => {};
    api.edit.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    await openPage();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByLabelText('Is this a reprint?'));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Close' }));
    expect(screen.getByText('Saving…')).toBeTruthy();
    finish({ reprint_note: null });
    await waitFor(() => expect(screen.queryByText('Saving…')).toBeNull());
    expect(screen.queryByRole('dialog')).toBeNull();
});

it('searches the failure date shown, not the timestamp behind it', async () => {
    const failed_at = '2026-12-09T18:00:00Z';
    api.getAll.mockResolvedValue([{ ...usage, failed: true, failed_at }]);
    await openPage();
    const search = screen.getByLabelText('Search usages');
    fireEvent.change(search, { target: { value: String(Date.parse(failed_at)) } });
    await waitFor(() => expect(screen.queryByText('Alpha')).toBeNull());
    fireEvent.change(search, { target: { value: 'Dec 9' } });
    expect(await screen.findByText('Alpha')).toBeTruthy();
});
