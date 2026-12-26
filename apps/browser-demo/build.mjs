// Builds dist/: the web app plus the API running in WebAssembly. Serve dist/ with any static file server.
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const work = join(here, 'build')
const site = join(work, 'site')
const dist = join(here, 'dist')
const run = (command, args, options) => execFileSync(command, args, { stdio: 'inherit', ...options })

rmSync(work, { recursive: true, force: true })
rmSync(dist, { recursive: true, force: true })
mkdirSync(join(dist, 'demo'), { recursive: true })

run(process.env.PYTHON ?? 'python3', ['-m', 'pip', 'install', '--quiet', '--no-compile', '--target', site, '--python-version', '3.14', '--implementation', 'cp',
  '--abi', 'cp314', '--abi', 'none', '--platform', 'pyemscripten_2026_0_wasm32', '--platform', 'any', '--only-binary=:all:', '-r', join(here, 'requirements.txt')])
cpSync(join(here, '../../services/api/app'), join(site, 'app'), { recursive: true, filter: (path) => !path.includes('__pycache__') })
cpSync(join(here, 'server.py'), join(site, 'server.py'))
run(process.env.PYTHON ?? 'python3', ['-c', `
import pathlib, sys, zipfile
root = pathlib.Path(sys.argv[1])
skip = ("sqlalchemy/dialects/mysql", "sqlalchemy/dialects/oracle", "sqlalchemy/dialects/mssql", "sqlalchemy/testing", "bin/", "/tests/", "redis/commands/search")
with zipfile.ZipFile(sys.argv[2], "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_file() and path.suffix not in {".pyi", ".pyx", ".pxd"} and "__pycache__" not in name and not any(part in name for part in skip):
            archive.write(path, name)
`, site, join(work, 'site.zip')])

// Text files, because some static hosts refuse archives.
const pyodide = join(here, 'node_modules/pyodide')
const encoded = readFileSync(join(work, 'site.zip')).toString('base64')
writeFileSync(join(dist, 'demo/site.txt'), encoded)
writeFileSync(join(dist, 'demo/stdlib.txt'), readFileSync(join(pyodide, 'python_stdlib.zip')).toString('base64'))
for (const file of ['pyodide.mjs', 'pyodide.asm.mjs', 'pyodide.asm.wasm', 'pyodide-lock.json']) cpSync(join(pyodide, file), join(dist, 'demo', file))
cpSync(join(here, 'worker.js'), join(dist, 'demo/worker.js'))
const build = createHash('sha256').update(encoded).digest('hex').slice(0, 12)
writeFileSync(join(dist, 'demo/bridge.js'), readFileSync(join(here, 'bridge.js'), 'utf8').replace('__BUILD__', build))

const web = join(here, '../web')
run('npx', ['vite', 'build', '--base', './', '--outDir', join(work, 'web')], { cwd: web, env: { ...process.env, VITE_ROUTER: 'memory', VITE_API_BASE_URL: '/api/v1' } })
cpSync(join(work, 'web/assets'), join(dist, 'assets'), { recursive: true })
const page = readFileSync(join(work, 'web/index.html'), 'utf8')
  .replace(/\s*<link rel="icon"[^>]*>/, '')
  .replace('</title>', `</title>
    <meta name="claude:search" content="MarketOS demo. A working product analytics app for an invented online shop, ShopEase. Ask why a metric changed and get an answer with evidence, tested explanations and customer quotes. Also has charts, releases, feedback search, experiments and CSV import. All data is made up and stays in the viewer's browser." />
    <script type="module" src="./demo/bridge.js"></script>
    <style>
      #demo-cover { position: fixed; inset: 0; z-index: 50; display: grid; place-content: center; gap: 6px; padding: 24px; background: radial-gradient(circle at 75% 30%, #c9c1f8, transparent 45%), linear-gradient(140deg, #f3f3f8, #cbc9dd); color: #17171a; text-align: center; font: 16px/1.5 "Figtree Variable", system-ui, sans-serif; }
      #demo-cover strong { font-size: 24px; }
      #demo-cover p { margin: 0; max-width: 46ch; }
    </style>`)
  .replace('<div id="root">', `<div id="demo-cover"><strong>MarketOS</strong><p id="demo-status" role="status">Downloading…</p><p>The first start takes about 15 seconds. Everything runs in this browser tab.</p></div>
    <div id="root">`)
writeFileSync(join(dist, 'index.html'), page)
