import { useLayoutEffect, useRef, type ReactNode } from 'react';

interface WizardStepFieldsProps {
    currentStep: number;
    disabled: boolean;
    className: string;
    children: ReactNode;
}

/** Keep the tab order inside the newly mounted step. A failed validation
 * leaves the step unchanged and the form's invalid-field focus takes priority. */
export function WizardStepFields({ currentStep, disabled, className, children }: WizardStepFieldsProps) {
    const fields = useRef<HTMLFieldSetElement>(null);
    const previousStep = useRef(currentStep);
    useLayoutEffect(() => {
        if (previousStep.current === currentStep) return;
        previousStep.current = currentStep;
        const group = fields.current;
        if (!group || group.disabled) return;
        const candidates = group.querySelectorAll<HTMLElement>(
            'input:not([type="hidden"]), select, textarea, button, [tabindex="0"]',
        );
        for (const field of candidates) {
            if (field.tabIndex < 0 || field.matches(':disabled, [readonly], [aria-disabled="true"]')
                || field.closest('[hidden], [inert], [aria-hidden="true"]')) continue;
            field.focus();
            if (document.activeElement === field) return;
        }
        group.focus();
    }, [currentStep]);

    return (
        <fieldset ref={fields} tabIndex={-1} disabled={disabled} className={className}>
            {children}
        </fieldset>
    );
}
