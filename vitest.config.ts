import { defineConfig, mergeConfig } from 'vitest/config'
import viteConfig from './vite.config'

// Test-only config. Kept separate so the production build config (vite.config.ts) is untouched.
export default mergeConfig(
  viteConfig,
  defineConfig({
    test: {
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      include: ['src/**/*.test.{ts,tsx}'],
      css: false,
      restoreMocks: true,
    },
  }),
)
