import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// base './' so the built index.html loads over file:// in Electron
export default defineConfig({ base: './', plugins: [react()] })
