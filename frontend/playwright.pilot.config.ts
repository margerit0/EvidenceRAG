import { defineConfig } from '@playwright/test';
import persistence from './playwright.persistence.config';

export default defineConfig({
  ...persistence,
  name: 'shared-pilot',
  testMatch: ['identity.spec.ts', 'knowledge-ingestion.spec.ts'],
  timeout: 180_000,
  outputDir: 'test-results/pilot',
  use: { ...persistence.use, ignoreHTTPSErrors: true },
});
