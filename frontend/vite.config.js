import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Backend is on 5050. Vite cannot share that port, so the UI stays on 5174
// and proxies /api to the FastAPI process.
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5174,
    strictPort: true,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:5050",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
