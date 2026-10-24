import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { PaginationState } from '@tanstack/react-table';
import { AxiosError } from 'axios';
import { useNavigate } from 'react-router-dom';
import { clearMachine, newEditMachineType, failMachine, fetchMachineGroupsPublic, fetchMachines, fetchMachineSchema, fetchMachineStatus, useMachine, fetchMachineTypes, deleteMachineType, fetchMachineGroups, newEditMachineGroup, deleteMachineGroup, deleteMachine, newEditMachine, fetchFailableMachines, clearFinishedMachines} from 'src/apis/MachinesAPI';

export function useMachines(pagination?: PaginationState) {
    return useQuery({
        queryKey: ['machine', pagination],
        queryFn: () => pagination ? fetchMachines(pagination.pageIndex*pagination.pageSize, pagination.pageSize) : fetchMachines(),
        placeholderData: keepPreviousData,
        initialData: [],
    });
}

export function useMachinesLength() {
    return useQuery({
        queryKey: ['machine', 'length'],
        queryFn: async () => (await fetchMachines()).length,
    });
}


export function useMachineSchema(machineId?: string) {
    return useQuery({
        queryKey: ['machine', 'schema', machineId],
        queryFn: () => fetchMachineSchema(machineId!),
        initialData: undefined,
        enabled: !!machineId && machineId !== '0'
    })
}

export function useMachineGroupsPublic() {
    return useQuery({
        queryKey: ['machine', 'status', 'groups', 'public'],
        queryFn: fetchMachineGroupsPublic,
        initialData: []
    })
}

export function useMachineStatus(refetchInterval?: number) {
    return useQuery({
        queryKey: ['machine', 'status'],
        queryFn: fetchMachineStatus,
        initialData: [],
        refetchInterval
    });
}

export function useFailableMachines() {
    return useQuery({
        queryKey: ["machine", "failable"],
        queryFn: async () => new Set(await fetchFailableMachines()),
        initialData: new Set()
    })
}

export function useMachineClear() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: clearMachine,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['machine', 'status'] });
        },
        onError: (error) => {
            if (error instanceof AxiosError) {
                alert(error.response?.status);
                switch (error.response?.status) {
                    case 404:
                        alert('Machine not found. Please check the machine ID.');
                        break;
                    case 403:
                        alert('Error, not authenticated. Must be logged in to clear machines.');
                        break;
                    default:
                        alert(`Failed to clear machine: ${error.response?.statusText}`);
                        break;
                }
            } else {
                alert(`Failed to clear machine: ${error.message}`);
            }
        }
    });
}

export function useMachineClearFinished() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: clearFinishedMachines,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ["machine", "status"] });
        },
        onError: (error) => {
            if (error instanceof AxiosError) {
                alert(error.response?.status);
                switch (error.response?.status) {
                    case 404:
                        alert('Machine not found. Please check the machine ID.');
                        break;
                    case 403:
                        alert('Error, not authenticated. Must be logged in to clear machines.');
                        break;
                    default:
                        alert(`Failed to clear machine: ${error.response?.statusText}`);
                        break;
                }
            } else {
                alert(`Failed to clear machine: ${error.message}`);
            }
        }
    });
}

export function useMachineFail() {
    const queryClient = useQueryClient();
    const navigate = useNavigate();
    return useMutation({
        mutationFn: failMachine,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['machine', 'status'] });
            navigate('/status');
        },
        onError: (error) => {
            console.error(error);
            alert('An error occurred, please try again.');
        }
    })
}

export function useMachineUse(setStatus: (text: string, type: "error" | "success" | "warning" | "" ) => void) {
    const queryClient = useQueryClient();
    const navigate = useNavigate();
    return useMutation({
        mutationFn: useMachine,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['machine', 'status'] });
            navigate('/status');
        },
        onError: (error) => {
            if (error instanceof AxiosError) {
                const detail: string = error?.response?.data?.detail ?? "";
                // alert(error.response?.status);
                switch (error.response?.status) {
                    case 422:
                        const problems = Array.isArray(error?.response?.data?.detail)
                            ? error.response.data.detail.map((d: any) => `${(d.loc ?? []).slice(1).join(' → ')}: ${d.msg}`).join('; ')
                            : detail;
                        console.error("Usage form rejected:", error?.response?.data);
                        setStatus(`Some of the form data was invalid${problems ? ` (${problems})` : ''}. Please check the form and try again.`, 'error');
                    case 409:
                        if (/maintenance/i.test(detail))
                            setStatus('This machine is under maintenance and can\'t be used right now.', 'error');
                        else if (/disabled/i.test(detail))
                            setStatus('This machine is disabled and can\'t be used.', 'error');
                        else
                            setStatus('This machine is already in use. Please clear it before submitting a new usage.', 'error');
                        break;
                    case 404:
                        setStatus('The selected machine does not exist.', 'error');
                        break;
                    case 403:
                        setStatus('You are not permitted to use this machine.', 'error');
                        break;
                    case 400:
                        if (/just claimed by another/i.test(detail)) {
                            setStatus(detail, 'error');
                            break;
                        }
                    default:
                        console.error(error);
                        setStatus(`An error occurred. Please try again.`, 'error');
                        break;
                }
            } else {
                setStatus(`Failed to use machine: ${error.message}`, 'error');
            }
        },
    });
}

export function useMachineNewEdit() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: newEditMachine,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['machine'] });
        },
        onError: (error, {id}) => {
            if (error instanceof AxiosError) {
                switch (error.response?.status) {
                    case 422:
                        alert('Validation Failed.');
                        break;
                    default:
                        console.error(error);
                        alert(`An error occurred. Please try again.`);
                        break;
                }
            } else {
                alert(`Failed to ${id ? 'edit' : 'create'} machine type: ${error.message}`);
            }
        }
    });
}

export function useMachineDelete() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: deleteMachine,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['machine'] });
        },
        onError: (error) => {
            if (error instanceof AxiosError) {
                switch (error.response?.status) {
                    case 422:
                        alert('Validation Failed.');
                        break;
                    default:
                        console.error(error);
                        alert(`An error occurred. Please try again.`);
                        break;
                }
            } else {
                alert(`Failed to delete machine type: ${error.message}`);
            }
        }
    });
}

export function useMachineTypes(pagination?: PaginationState) {
    return useQuery({
        queryKey: ['machine', 'type', pagination],
        queryFn: () => pagination ? fetchMachineTypes(pagination.pageIndex*pagination.pageSize, pagination.pageSize) : fetchMachineTypes(),
        placeholderData: keepPreviousData,
        initialData: []
    })
}

export function useMachineTypesLength() {
    return useQuery({
        queryKey: ['machine', 'type', 'length'],
        queryFn: async () => (await fetchMachineTypes()).length,
    })
}

export function useMachineTypeNewEdit() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: newEditMachineType,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['machine', 'type'] });
        },
        onError: (error, {id}) => {
            if (error instanceof AxiosError) {
                switch (error.response?.status) {
                    case 422:
                        alert('Validation Failed.');
                        break;
                    default:
                        console.error(error);
                        alert(`An error occurred. Please try again.`);
                        break;
                }
            } else {
                alert(`Failed to ${id ? 'edit' : 'create'} machine type: ${error.message}`);
            }
        }
    });
}

export function useMachineTypeDelete() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: deleteMachineType,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['machine', 'type'] });
        },
        onError: (error) => {
            if (error instanceof AxiosError) {
                switch (error.response?.status) {
                    case 422:
                        alert('Validation Failed.');
                        break;
                    default:
                        console.error(error);
                        alert(`An error occurred. Please try again.`);
                        break;
                }
            } else {
                alert(`Failed to delete machine type: ${error.message}`);
            }
        }
    });
}

export function useMachineGroups(pagination?: PaginationState) {
    return useQuery({
        queryKey: ['machine', 'group', pagination],
        queryFn: async () => {
            const [groups, machines] = await Promise.all([
                await (pagination ? fetchMachineGroups(pagination.pageIndex*pagination.pageSize, pagination.pageSize) : fetchMachineGroups()),
                await fetchMachines()
            ]);
            const mappings = machines.reduce((pre, m) => ({
                ...pre,
                [m.id]: m.name
            }), {} as Record<string, string>);
            return groups.map(g => ({
                ...g,
                machines: g.machine_ids.map(id => ({
                    id,
                    name: mappings[id]
                })),
                machine_names: g.machine_ids.map(id => mappings[id])
            }));
        },
        placeholderData: keepPreviousData,
        initialData: []
    });
}

export function useMachineGroupsLength() {
    return useQuery({
        queryKey: ['machine', 'group', 'length'],
        queryFn: async () => (await fetchMachineGroups()).length,
    })
}

export function useMachineGroupNewEdit() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: newEditMachineGroup,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['machine', 'group'] });
        },
        onError: (error, {id}) => {
            if (error instanceof AxiosError) {
                switch (error.response?.status) {
                    case 422:
                        alert('Validation Failed.');
                        break;
                    default:
                        console.error(error);
                        alert(`An error occurred. Please try again.`);
                        break;
                }
            } else {
                alert(`Failed to ${id ? 'edit' : 'create'} machine group: ${error.message}`);
            }
        }
    });
}

export function useMachineGroupDelete() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: deleteMachineGroup,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['machine', 'group'] });
        },
        onError: (error) => {
            if (error instanceof AxiosError) {
                switch (error.response?.status) {
                    case 422:
                        alert('Validation Failed.');
                        break;
                    default:
                        console.error(error);
                        alert(`An error occurred. Please try again.`);
                        break;
                }
            } else {
                alert(`Failed to delete machine group: ${error.message}`);
            }
        }
    });
}