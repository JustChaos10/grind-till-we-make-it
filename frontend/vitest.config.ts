import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  test: {
    // Tests get a DOM unless the file opts out with `// @vitest-environment node`, which saves
    // building a jsdom window. A file that opts out and then uses the DOM fails with a ReferenceError.
    environment: 'jsdom',
    // Threads start faster than child processes, and each file still gets a fresh worker.
    pool: 'threads',
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true,
    clearMocks: true,
  },
})
