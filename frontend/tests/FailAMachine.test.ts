import { describe, expect, it } from 'vitest';
import { faultsForMachineType } from 'src/components/MyForge/tabs/FailAMachine';

describe('faultsForMachineType', () => {
    it('uses filament printer faults for unknown or missing types', () => {
        expect(faultsForMachineType('Prusa Mk4s')).toEqual(['Layer Shift', 'Filament Jam', 'Lack of Bed Adhesion', 'Other']);
        expect(faultsForMachineType(undefined)).toContain('Layer Shift');
    });

    it('matches resin, laser and sticker machines by name', () => {
        expect(faultsForMachineType('Resin Printer')).toContain('Supports Failed');
        expect(faultsForMachineType('laser cutter')).toContain("Didn't Cut Through");
        expect(faultsForMachineType('Sticker Printer')).toContain('Material Jammed');
    });

    it('always ends with Other', () => {
        expect(faultsForMachineType('laser cutter').at(-1)).toBe('Other');
    });
});
