import './vitest.setup.node';
import '@testing-library/jest-dom/vitest';
import {
    Blob as NodeBlob,
    File as NodeFile,
} from 'node:buffer';
import {
    ReadableStream as NodeReadableStream,
    TransformStream as NodeTransformStream,
    WritableStream as NodeWritableStream,
} from 'node:stream/web';
import { cleanup } from '@testing-library/react';
import type { server } from '@test/mocks/server';
import './src/i18n';

// vmThreads + jsdom omits Web Streams globals that MSW and undici require,
// and exposes a separate jsdom Blob/File constructor from the Node undici fetch realm.
const ensureGlobal = (name: string, value: unknown) => {
    if (typeof Reflect.get(globalThis, name) === 'undefined') {
        Object.defineProperty(globalThis, name, {
            value,
            configurable: true,
            writable: true,
        });
    }
};

ensureGlobal('ReadableStream', NodeReadableStream);
ensureGlobal('TransformStream', NodeTransformStream);
ensureGlobal('WritableStream', NodeWritableStream);

if (typeof globalThis.Blob !== 'undefined' && !(new NodeBlob([]) instanceof globalThis.Blob)) {
    Object.defineProperty(globalThis, 'Blob', {
        value: NodeBlob,
        configurable: true,
        writable: true,
    });
    if (typeof NodeFile !== 'undefined') {
        Object.defineProperty(globalThis, 'File', {
            value: NodeFile,
            configurable: true,
            writable: true,
        });
    }
}

class StorageMock {
    private store = new Map<string, string>();

    getItem(key: string) {
        return this.store.has(key) ? this.store.get(key)! : null;
    }

    setItem(key: string, value: string) {
        this.store.set(key, String(value));
    }

    removeItem(key: string) {
        this.store.delete(key);
    }

    clear() {
        this.store.clear();
    }
}

const ensureStorage = (name: 'localStorage' | 'sessionStorage') => {
    const target = typeof window !== 'undefined' ? window : globalThis;
    // Avoid reading `target[name]` directly: in newer Node versions this can trigger
    // the built-in WebStorage getter and emit warnings.
    const descriptor = Object.getOwnPropertyDescriptor(target, name);
    if (descriptor && descriptor.configurable === false) {
        return;
    }

    Object.defineProperty(target, name, {
        value: new StorageMock(),
        configurable: true,
    });
};

ensureStorage('localStorage');
ensureStorage('sessionStorage');

// Radix UI Select relies on Pointer Events + pointer capture APIs which are not
// implemented in JSDOM. Provide minimal no-op polyfills for test environment.
if (typeof HTMLElement !== 'undefined') {
    if (typeof HTMLElement.prototype.hasPointerCapture !== 'function') {
        HTMLElement.prototype.hasPointerCapture = () => false;
    }
    if (typeof HTMLElement.prototype.setPointerCapture !== 'function') {
        HTMLElement.prototype.setPointerCapture = () => {};
    }
    if (typeof HTMLElement.prototype.releasePointerCapture !== 'function') {
        HTMLElement.prototype.releasePointerCapture = () => {};
    }
}

// JSDOM doesn't implement scrollIntoView; Radix Select calls it when opening.
if (typeof Element !== 'undefined' && typeof Element.prototype.scrollIntoView !== 'function') {
    Element.prototype.scrollIntoView = () => {};
}

type GlobalWithTestCleanupHooks = typeof globalThis & {
    __RISKHUB_MSW_SERVER__?: typeof server;
    __RISKHUB_RESET_SESSION_STORE__?: () => void;
    __RISKHUB_RESET_AUTH_CONFIG__?: () => void;
    __RISKHUB_CLEANUP_QUERY_CLIENTS__?: () => Promise<void>;
};

const nativeFetch = globalThis.fetch;
let mswServer: typeof server | null = null;
let mswBootPromise: Promise<typeof globalThis.fetch> | null = null;
let mswFetch: typeof globalThis.fetch | null = null;

async function ensureMswListening(): Promise<typeof globalThis.fetch> {
    if (mswFetch) {
        return mswFetch;
    }
    if (!mswBootPromise) {
        mswBootPromise = (async () => {
            const currentFetch = globalThis.fetch;
            try {
                const mod = await import('@test/mocks/server');
                mswServer = mod.server;
                // Restore nativeFetch while MSW attaches its interceptor so MSW wraps
                // the underlying fetch rather than this lazy shim or a test spy.
                globalThis.fetch = nativeFetch;
                mswServer.listen({ onUnhandledRequest: 'error' });
                mswFetch = globalThis.fetch;
                if (currentFetch !== lazyMswFetch) {
                    globalThis.fetch = currentFetch;
                }
                return mswFetch;
            } catch (error) {
                mswBootPromise = null;
                globalThis.fetch = currentFetch;
                throw error;
            }
        })();
    }
    return mswBootPromise;
}

const lazyMswFetch: typeof globalThis.fetch = async (input, init) => {
    const activeFetch = mswFetch ?? (await ensureMswListening());
    return activeFetch(input, init);
};

globalThis.fetch = lazyMswFetch;

afterEach(async () => {
    cleanup();
    if (typeof localStorage !== 'undefined') {
        localStorage.clear();
    }
    if (typeof sessionStorage !== 'undefined') {
        sessionStorage.clear();
    }
    const testGlobals = globalThis as GlobalWithTestCleanupHooks;
    testGlobals.__RISKHUB_RESET_SESSION_STORE__?.();
    // Clear auth config cache between tests to avoid cross-test leakage.
    testGlobals.__RISKHUB_RESET_AUTH_CONFIG__?.();
    if (testGlobals.__RISKHUB_CLEANUP_QUERY_CLIENTS__) {
        await testGlobals.__RISKHUB_CLEANUP_QUERY_CLIENTS__();
    }
    const activeServer = mswServer ?? testGlobals.__RISKHUB_MSW_SERVER__;
    activeServer?.resetHandlers();
});

afterAll(() => {
    const testGlobals = globalThis as GlobalWithTestCleanupHooks;
    const activeServer = mswServer ?? testGlobals.__RISKHUB_MSW_SERVER__;
    activeServer?.close();
    mswServer = null;
    mswBootPromise = null;
    mswFetch = null;
    globalThis.fetch = nativeFetch;
});
