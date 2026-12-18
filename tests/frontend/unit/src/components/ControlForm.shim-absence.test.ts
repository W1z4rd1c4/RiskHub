import fs from 'node:fs';
import path from 'node:path';

import { describe, expect, expectTypeOf, it } from 'vitest';
import type { ControlForm } from '@/components/control-form/ControlFormContainer';

describe('ControlForm.tsx 1-line shim is deleted', () => {
    it('shim file does not exist', () => {
        const shim = path.resolve(__dirname, '../../../../../frontend/src/components/ControlForm.tsx');
        expect(fs.existsSync(shim)).toBe(false);
    });

    it('canonical ControlFormContainer exports ControlForm', () => {
        const canonical = path.resolve(
            __dirname,
            '../../../../../frontend/src/components/control-form/ControlFormContainer.tsx',
        );
        expect(fs.existsSync(canonical)).toBe(true);
        const source = fs.readFileSync(canonical, 'utf8');
        expect(source).toMatch(
            /\bexport\s+(?:(?:async\s+)?function\s+ControlForm\b|(?:const|let|var)\s+ControlForm\b|\{[^}]*\bControlForm\b[^}]*\})/,
        );
        expectTypeOf<typeof ControlForm>().toBeFunction();
    });
});
