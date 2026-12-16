import { describe, expect, it } from 'vitest';

import { StepIndicator } from '@/components/ui/StepIndicator';
import { WizardStepFields } from '@/components/ui/WizardStepFields';
import { render, screen } from '@test/render';

function Wizard({ step, disabled = false }: { step: number; disabled?: boolean }) {
    return (
        <>
            <StepIndicator
                steps={['Details', 'Ownership'].map((title) => ({ id: title, title, icon: () => null }))}
                currentStep={step}
                isStepClickable={() => true}
                onStepClick={() => undefined}
            />
            <WizardStepFields currentStep={step} disabled={disabled} className="">
                <input type="hidden" />
                <input disabled aria-label="Disabled field" />
                <input readOnly aria-label="Locked field" />
                <input aria-label={step === 0 ? 'Name' : 'Owner'} />
                <textarea aria-label="Notes" />
            </WizardStepFields>
        </>
    );
}

describe('Wizard step transitions', () => {
    it('announces progress and focuses the first editable field on forward and backward steps', () => {
        const { rerender } = render(<Wizard step={0} />);
        expect(screen.getByLabelText('Name')).not.toHaveFocus();
        rerender(<Wizard step={1} />);
        expect(screen.getByText('Step 2 of 2 – Ownership')).toHaveAttribute('aria-live', 'polite');
        expect(screen.getByLabelText('Owner')).toHaveFocus();
        rerender(<Wizard step={0} />);
        expect(screen.getByLabelText('Name')).toHaveFocus();
    });

    it('leaves validation focus intact on the same step and ignores disabled fields', () => {
        const { rerender } = render(<Wizard step={0} />);
        const notes = screen.getByLabelText('Notes');
        notes.focus();
        rerender(<Wizard step={0} />);
        expect(notes).toHaveFocus();
        rerender(<Wizard step={1} disabled />);
        expect(screen.getByLabelText('Owner')).not.toHaveFocus();
    });
});
