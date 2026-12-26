# MarketOS web app

React 19, TypeScript and Vite. See the [root README](../../README.md) for setup.

```bash
npm install
npm run dev      # http://localhost:5173, expects the API on http://localhost:8000
npm test
npm run lint
npm run build
```

A production build calls the API on its own origin at `/api/v1`. Set `VITE_API_BASE_URL` at build time to use another address. Never put a secret in a `VITE_` variable: it ends up in the public files.
