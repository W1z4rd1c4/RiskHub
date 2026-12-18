/**
 * MSW server for tests.
 */
import { setupServer } from 'msw/node';
import { handlers } from './handlers';

export const server = setupServer(...handlers);

const MSW_SERVER_KEY = '__RISKHUB_MSW_SERVER__' as const;
(globalThis as typeof globalThis & { [MSW_SERVER_KEY]?: typeof server })[MSW_SERVER_KEY] = server;
