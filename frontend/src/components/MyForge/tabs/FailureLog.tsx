import React from 'react';
import Table, { ColumnDef, TableHead, formatCell, useFullList } from '../components/Table';
import { UsageFailure } from 'src/interfaces';
import { dateAndTime, failureTime } from './Usages';

import '../styles/TabStyles.scss';

const startedAt = (failure: UsageFailure) =>
    failure.time_started ? `Started ${dateAndTime.format(new Date(failure.time_started))}` : '';

const failedAt = (failure: UsageFailure) => {
    const time = failureTime(failure);
    return time === null ? '—' : dateAndTime.format(time);
};

const columns: ColumnDef<UsageFailure>[] = [
    {
        key: 'failed',
        label: 'Failed',
        render: (f) => (
            <span className="cell-stack">
                <strong>{failedAt(f)}</strong>
                <small>{startedAt(f)}</small>
            </span>
        ),
        text: (f) => `${failedAt(f)} ${startedAt(f)}`.trim(),
        sortValue: failureTime,
    },
    { key: 'member', label: 'Member', render: (f) => f.user_rcsid },
    { key: 'machine', label: 'Machine', render: (f) => f.machine },
    {
        key: 'percentage',
        label: 'Done',
        // Left blank by the volunteer when nobody could tell how far it got
        render: (f) => (f.failure_percentage === null ? '—' : `${f.failure_percentage}%`),
    },
    { key: 'reason', label: 'What Went Wrong', render: (f) => formatCell(f.error_message) },
    { key: 'faults', label: 'Faults', render: (f) => formatCell(f.noticeable_faults) },
];

const FailureLog: React.FC = () => {
    const { data, loading, loadingMore, error, truncated } = useFullList<UsageFailure>('failures', {
        params: { descending: true },
    });

    return (
        <div className='tab-column-cover align-center'>
            <TableHead heading="Failure Log" />
            <Table<UsageFailure>
                columnDefs={columns}
                compact
                data={data}
                loading={loading}
                loadingMore={loadingMore}
                error={error}
                truncated={truncated}
                rowKey={(f) => f.usage_id}
                itemNoun="failures"
                searchLabel="Search failures"
                searchPlaceholder="Search member, machine, fault…"
                emptyMessage="No failures have been reported."
            />
        </div>
    );
};

export default FailureLog;
