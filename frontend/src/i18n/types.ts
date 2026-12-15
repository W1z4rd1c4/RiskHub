import type { resources } from './allResources';
import type { namespaces, SupportedLanguage } from './index';

// Re-export SupportedLanguage for convenience
export type { SupportedLanguage };

// Extract namespace names
export type Namespace = typeof namespaces[number];

// Type-safe resources
export type Resources = typeof resources;

// Augment i18next types for type-safe translations
declare module 'i18next' {
    interface CustomTypeOptions {
        defaultNS: 'common';
        resources: Resources['en'];
    }
}
