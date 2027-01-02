import React, { useState } from 'react';
import Table, { ColumnDef, DeleteItem, TableHead, formatCell, useFullList } from '../components/Table';
import { AdminCheck, AdminField, AdminFormDialog, errorMessage } from '../../Admin/AdminForm';
import { showAlert } from 'src/components/shared/SiteDialogs';
import { OmniAPI } from 'src/apis/OmniAPI';
import { MachineUsageDetails } from 'src/interfaces';
import { UserPermission } from 'src/enums';
import useAuth from '../../Auth/useAuth';
import { dateAndTime, failureTime, formatDuration } from './Usages';

import '../styles/TabStyles.scss';

const MAX_HOURS = 168; // A week, the longest the backend accepts

const startedAt = (usage: MachineUsageDetails) => dateAndTime.format(new Date(usage.time_started));
const durationAndSemester = (usage: MachineUsageDetails) =>
    [formatDuration(usage.duration), usage.semester].filter(Boolean).join(' · ');
const money = (cost: number) => `$${Number(cost).toFixed(2)}`;

// A value with a smaller line under it, so the table fits without scrolling
const stacked = (value: string, note?: string | null) => (
    <span className="cell-stack">
        <strong>{value}</strong>
        {note && <small>{note}</small>}
    </span>
);

const failedCell = (usage: MachineUsageDetails) => {
    const time = failureTime(usage);
    return time === null ? formatCell(Boolean(usage.failed)) : dateAndTime.format(time);
};

const columns: ColumnDef<MachineUsageDetails>[] = [
    {
        key: 'member',
        label: 'Member',
        render: (u) => stacked(u.user_name, u.user_rcsid),
        text: (u) => `${u.user_name} (${u.user_rcsid})`,
    },
    {
        key: 'machine',
        label: 'Machine',
        render: (u) => stacked(u.machine_name, u.machine_type_name),
        text: (u) => `${u.machine_name} (${formatCell(u.machine_type_name)})`,
    },
    {
        key: 'started',
        label: 'Started',
        render: (u) => stacked(startedAt(u), durationAndSemester(u)),
        text: (u) => `${startedAt(u)} (${durationAndSemester(u)})`,
        sortValue: (u) => new Date(u.time_started).getTime(),
    },
    {
        key: 'materials',
        label: 'Materials',
        render: (u) => formatCell(u.materials.map((m) =>
            `${m.name}: ${Number(m.amount)}${m.units}${m.is_own_material ? ' (own)' : ''}`)),
    },
    {
        key: 'cost',
        label: 'Cost',
        render: (u) => stacked(money(u.cost), u.is_reprint ? 'Reprint' : null),
        text: (u) => `${money(u.cost)}${u.is_reprint ? ' (Reprint)' : ''}`,
        sortValue: (u) => Number(u.cost),
    },
    {
        key: 'failed',
        label: 'Failed',
        render: failedCell,
        text: failedCell,
        sortValue: failureTime,
    },
];

const EditUsage: React.FC<{ usage: MachineUsageDetails; onClose: () => void; onSaved: () => void }> = ({ usage, onClose, onSaved }) => {
    const loggedMinutes = Math.floor(usage.duration / 60);
    const [hours, setHours] = useState(String(Math.floor(loggedMinutes / 60)));
    const [minutes, setMinutes] = useState(String(loggedMinutes % 60));
    const [isReprint, setIsReprint] = useState(Boolean(usage.is_reprint));
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');

    const save = async () => {
        const total = Number(hours) * 60 + Number(minutes);
        // Only what changed is sent, so the rest stays exactly as it was logged
        const changes: { duration_seconds?: number; is_reprint?: boolean } = {};
        if (total !== loggedMinutes) {
            if (total < 1 || total > MAX_HOURS * 60) {
                setError('Duration must be between 1 minute and 7 days.');
                return;
            }
            changes.duration_seconds = total * 60;
        }
        if (isReprint !== Boolean(usage.is_reprint)) changes.is_reprint = isReprint;
        if (Object.keys(changes).length === 0) {
            onClose();
            return;
        }

        setBusy(true);
        setError('');
        try {
            const result = await OmniAPI.edit('edit', usage.id, changes);
            onSaved();
            onClose();
            // Why a usage marked as a reprint was charged anyway
            if (result.reprint_note) showAlert(result.reprint_note, 'Usage saved');
        } catch (err) {
            setError(errorMessage(err, 'Could not save the usage.'));
            setBusy(false);
        }
    };

    return (
        <AdminFormDialog
            open
            onOpenChange={(open) => { if (!open && !busy) onClose(); }}
            title="Editing a Usage"
            onSubmit={save}
            busy={busy}
            error={error}
        >
            <p className="admin-form__text">{usage.user_name} on {usage.machine_name}, started {startedAt(usage)}, charged {money(usage.cost)}.</p>
            <AdminField label="Hours" htmlFor="usage-hours">
                <input id="usage-hours" type="number" min="0" max={MAX_HOURS} step="1" value={hours} onChange={(e) => setHours(e.target.value)} required />
            </AdminField>
            <AdminField label="Minutes" htmlFor="usage-minutes">
                <input id="usage-minutes" type="number" min="0" max="59" step="1" value={minutes} onChange={(e) => setMinutes(e.target.value)} required />
            </AdminField>
            <AdminCheck id="usage-reprint" label="Is this a reprint?" checked={isReprint} onChange={setIsReprint} />
        </AdminFormDialog>
    );
};

const MachineUsages: React.FC = () => {
    const { hasPermission } = useAuth();
    const [editing, setEditing] = useState<MachineUsageDetails | null>(null);
    // The backend lists them most recent first
    const { data, loading, loadingMore, error, truncated, refresh } = useFullList<MachineUsageDetails>('usages');

    return (
        <div className='tab-column-cover align-center'>
            <TableHead heading="Machine Usages" />
            <Table<MachineUsageDetails>
                columnDefs={columns}
                compact
                data={data}
                loading={loading}
                loadingMore={loadingMore}
                error={error}
                truncated={truncated}
                rowKey={(u) => u.id}
                itemNoun="usages"
                searchLabel="Search usages"
                searchPlaceholder="Search member, machine, material…"
                emptyMessage="No machine has been used yet."
                canEdit={hasPermission(UserPermission.CAN_EDIT_MACHINE_USAGES)}
                onEdit={setEditing}
                canDelete={hasPermission(UserPermission.CAN_DELETE_MACHINE_USAGES)}
                onDelete={(u) => DeleteItem('usages', {
                    id: u.id,
                    name: `${u.user_name}’s ${u.machine_name} usage from ${startedAt(u)} (${money(u.cost)})`,
                }, refresh)}
            />
            {editing && <EditUsage usage={editing} onClose={() => setEditing(null)} onSaved={refresh} />}
        </div>
    );
};

export default MachineUsages;
