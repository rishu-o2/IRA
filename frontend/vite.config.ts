import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
    cors: true,
    proxy: {
      "/command": "http://127.0.0.1:8766",
      "/face": "http://127.0.0.1:8766",
      "/health": "http://127.0.0.1:8766",
      "/status": "http://127.0.0.1:8766",
      "/listen": "http://127.0.0.1:8766",
      "/execute": "http://127.0.0.1:8766",
      "/virtual_world": "http://127.0.0.1:8766"
    }
  }
});
