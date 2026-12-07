import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    include: ['packages/*/test/**/*.test.ts'],
    testTimeout: 20_000,
    // `npx vitest run packages/adapter-kit --coverage` measures the kit (not the framework examples).
    // Thresholds sit two points below the totals recorded in ../../docs/coverage.md; raise them when
    // coverage rises. tests/test_packaging.py keeps `statements` and that document within three points.
    coverage: {
      provider: 'v8',
      include: ['packages/adapter-kit/src/**'],
      reporter: ['text', 'json-summary'],
      reportsDirectory: 'coverage',
      thresholds: { statements: 94, branches: 83, functions: 94, lines: 93 },
    },
  },
});
