import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    globals: true,
    // The theme provider writes to document.head and documentElement, so the
    // tests need a real DOM rather than assertions about strings.
    environment: 'jsdom',
    setupFiles: ['tests/setup.ts'],
    // Builds dist/ when it is missing or stale, before any test reads it, so
    // `npm test`, `npx vitest` and scripts/criterion-vitest.cjs need no build
    // step of their own (see the file for why not `pretest`).
    globalSetup: ['tests/globalSetup.ts'],
    include: ['tests/**/*.test.{ts,tsx}'],
    restoreMocks: true,
  },
});
