// Boots Python, serves API requests posted from the page, and saves the database in this browser.
import { loadPyodide } from './pyodide.mjs'

const jar = new Map()
let handle
let queue = Promise.resolve()

const decode = async (name) => {
  const response = await fetch(new URL(name, import.meta.url))
  if (!response.ok) throw new Error(`${name} could not be loaded (${response.status})`)
  return response
}

function storage() {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open('marketos-demo', 1)
    open.onupgradeneeded = () => open.result.createObjectStore('state')
    open.onsuccess = () => resolve(open.result)
    open.onerror = () => reject(open.error)
  })
}

async function transact(mode, action) {
  const database = await storage()
  return new Promise((resolve, reject) => {
    const transaction = database.transaction('state', mode)
    const request = action(transaction.objectStore('state'))
    transaction.oncomplete = () => { database.close(); resolve(request.result) }
    transaction.onerror = transaction.onabort = () => { database.close(); reject(transaction.error) }
  })
}

let saveTimer
function saveSoon(python, secret) {
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => {
    const state = { version: BUILD, secret, cookies: [...jar], database: python.FS.readFile('/data/marketos.db') }
    // Private windows may refuse storage; the demo then simply starts fresh next time.
    transact('readwrite', (store) => store.put(state, 'current')).catch(() => undefined)
  }, 400)
}

const BUILD = new URL(import.meta.url).searchParams.get('build')
const progress = (text) => postMessage({ progress: text })

async function boot() {
  progress('Downloading')
  const [code, stdlib] = await Promise.all([decode('./site.txt'), decode('./stdlib.txt')])
  const unpack = async (response) => Uint8Array.from(atob(await response.text()), (item) => item.charCodeAt(0))
  const stdLibURL = URL.createObjectURL(new Blob([await unpack(stdlib)]))
  progress('Starting Python')
  const python = await loadPyodide({ indexURL: new URL('./', import.meta.url).href, stdLibURL })
  python.unpackArchive(await unpack(code), 'zip', { extractDir: '/site' })

  let saved = await transact('readonly', (store) => store.get('current')).catch(() => undefined)
  if (saved?.version !== BUILD) saved = undefined
  const secret = saved?.secret ?? [...crypto.getRandomValues(new Uint8Array(32))].map((item) => item.toString(16).padStart(2, '0')).join('')
  progress('Starting MarketOS')
  python.runPython("import sys; sys.path.insert(0, '/site')")
  const server = python.pyimport('server')
  server.configure(secret)
  if (saved) {
    python.FS.writeFile('/data/marketos.db', saved.database)
    for (const [name, value] of saved.cookies) jar.set(name, value)
  }
  server.load('/site')

  handle = async ({ method, target, headers, body }) => {
    if (jar.size) headers.push(['cookie', [...jar].map(([name, value]) => `${name}=${value}`).join('; ')])
    const list = python.toPy(headers)
    const bytes = python.toPy(new TextEncoder().encode(body ?? '')).tobytes()
    const result = await server.handle(method, target, list, bytes)
    const answer = { status: result.get('status'), headers: result.get('headers').toJs(), body: new TextDecoder().decode(result.get('body').toJs()) }
    result.destroy()
    for (const [name, value] of answer.headers) {
      if (name.toLowerCase() !== 'set-cookie') continue
      const [pair, ...attributes] = value.split(';')
      const split = pair.indexOf('=')
      const expired = attributes.some((item) => /^\s*max-age=0\s*$/i.test(item))
      if (expired) jar.delete(pair.slice(0, split))
      else jar.set(pair.slice(0, split), pair.slice(split + 1))
    }
    if (method !== 'GET' && answer.status < 400) saveSoon(python, secret)
    return answer
  }

  if (!saved) {
    progress('Making 90 days of sample data')
    const answer = await handle({ method: 'POST', target: '/api/v1/demo/session', headers: [['content-type', 'application/json']], body: '' })
    if (answer.status >= 400) throw new Error(answer.body)
  }
  postMessage({ ready: true })
}

const booted = boot().catch((error) => { postMessage({ failed: String(error?.message ?? error) }); throw error })

onmessage = ({ data }) => {
  // One database connection, so requests run one after another.
  queue = queue.then(async () => {
    try {
      await booted
      postMessage({ id: data.id, answer: await handle(data) })
    } catch (error) {
      postMessage({ id: data.id, error: String(error?.message ?? error) })
    }
  })
}
