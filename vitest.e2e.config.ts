import { defineConfig, mergeConfig } from 'vitest/config'
import viteConfig from './vite.config'

// LIVE end-to-end checks (src/e2e): need the FastAPI backend on the *_test database and the Vite dev server.
// Not part of `npm test`. See backend/scripts/e2e_server.py.
export default mergeConfig(
  viteConfig,
  defineConfig({
    test: { include: ['src/e2e/**/*.e2e.ts'], environment: 'node', testTimeout: 60_000, hookTimeout: 60_000, fileParallelism: false },
  }),
)
