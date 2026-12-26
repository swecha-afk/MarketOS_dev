// Sends the web app's API requests to the Python worker instead of the network.
const cover = document.getElementById('demo-cover')
const status = document.getElementById('demo-status')
const pending = new Map()
let next = 0
const worker = new Worker(new URL('./worker.js?build=__BUILD__', import.meta.url), { type: 'module' })

function fail(text) {
  status.textContent = `The demo could not start: ${text}. Try reloading, or use a current version of Chrome, Edge, Firefox or Safari.`
  status.setAttribute('role', 'alert')
}

worker.onerror = (event) => fail(event.message || 'the browser blocked it')
worker.onmessage = ({ data }) => {
  if (data.progress) status.textContent = `${data.progress}…`
  else if (data.failed) fail(data.failed)
  else if (data.ready) cover.remove()
  else {
    const { resolve, reject } = pending.get(data.id)
    pending.delete(data.id)
    if (data.error) return reject(new TypeError(data.error))
    const { status: code, headers, body } = data.answer
    resolve(new Response([204, 304].includes(code) ? null : body, { status: code, headers: headers.filter(([name]) => !/^(set-cookie|content-length)$/i.test(name)) }))
  }
}

const network = window.fetch.bind(window)
window.fetch = (input, options = {}) => {
  const target = typeof input === 'string' ? input : input.url ?? String(input)
  if (!target.startsWith('/api/v1/')) return network(input, options)
  return new Promise((resolve, reject) => {
    const id = next++
    pending.set(id, { resolve, reject })
    worker.postMessage({ id, method: options.method ?? 'GET', target, headers: [...new Headers(options.headers)], body: options.body ?? '' })
  })
}
