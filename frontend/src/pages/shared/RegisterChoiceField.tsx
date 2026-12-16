import { memo } from 'react';

import { Field } from '@/components/ui/field';
import { ThemedSelect, type SelectOption } from '@/components/ui/ThemedSelect';

interface RegisterChoiceProps<FieldName extends string> {
    field: FieldName;
    label: string;
    value: string;
    error?: string;
    options: SelectOption[];
    emptyLabel: string;
    testId: string;
    onChange: (field: FieldName, value: string) => void;
}

function Choice<FieldName extends string>({
    field, label, value, error, options, emptyLabel, testId, onChange,
}: RegisterChoiceProps<FieldName>) {
    return (
        <Field label={label} error={error}>
            {(control) => (
                <ThemedSelect
                    {...control}
                    value={value}
                    onValueChange={(next) => onChange(field, next)}
                    options={options}
                    allowEmpty
                    emptyLabel={emptyLabel}
                    placeholder={emptyLabel}
                    triggerTestId={testId}
                />
            )}
        </Field>
    );
}

// Keep each form's field names typed and skip unrelated menus while typing in text fields.
export const RegisterChoiceField = memo(Choice) as typeof Choice;
