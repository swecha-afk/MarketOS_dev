# Browser demo

Builds the web app and the API into static files. The API runs in a web worker with [Pyodide](https://pyodide.org), so the demo needs no server and no account. Data stays in the visitor's browser.

```bash
npm ci --prefix ../web
npm install
npm run build                              # set PYTHON=... to choose the interpreter that runs pip
python3 -m http.server 8200 -d dist
```

It is for trying MarketOS, not for real data. [ARCHITECTURE.md](../../ARCHITECTURE.md#browser-demo) lists how it differs from a deployment.
