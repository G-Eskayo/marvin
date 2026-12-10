import { createServer } from 'http'

const MAX_BODY_SIZE = 1024 * 1024 // 1MB max body size

export function createDeliverServer(onDeliver) {
  if (!onDeliver || typeof onDeliver !== 'function') {
    throw new Error('onDeliver callback is required')
  }

  return createServer(async (req, res) => {
    const url = new URL(req.url, `http://${req.headers.host}`)
    const pathname = url.pathname

    // POST /deliver — fan out a push message to all registered tokens
    if (req.method === 'POST' && pathname === '/deliver') {
      let bodySize = 0
      let body = ''

      try {
        for await (const chunk of req) {
          bodySize += chunk.length
          if (bodySize > MAX_BODY_SIZE) {
            res.writeHead(413, { 'Content-Type': 'application/json' }).end(
              JSON.stringify({ ok: false, error: 'Payload too large' })
            )
            return
          }
          body += chunk.toString()
        }

        let payload
        try {
          payload = JSON.parse(body)
        } catch {
          res.writeHead(400, { 'Content-Type': 'application/json' }).end(
            JSON.stringify({ ok: false, error: 'Invalid JSON' })
          )
          return
        }

        const { title, body: messageBody, collapseId, urgency } = payload

        if (!title || !messageBody) {
          res.writeHead(400, { 'Content-Type': 'application/json' }).end(
            JSON.stringify({ ok: false, error: 'title and body are required' })
          )
          return
        }

        try {
          const result = await onDeliver({ title, body: messageBody, collapseId }, urgency)
          // Already delivered (deduplicated) is a success: the phone has it (#162 review)
          const ok = !!result && (result.sent > 0 || result.deduplicated === true)
          res.writeHead(ok ? 200 : 400, { 'Content-Type': 'application/json' }).end(
            JSON.stringify({ ok, data: result, error: ok ? undefined : `No tokens reached (sent: ${result?.sent || 0})` })
          )
        } catch (err) {
          res.writeHead(400, { 'Content-Type': 'application/json' }).end(
            JSON.stringify({ ok: false, error: err.message })
          )
        }

        return
      } catch (err) {
        res.writeHead(400, { 'Content-Type': 'application/json' }).end(
          JSON.stringify({ ok: false, error: 'Request error' })
        )
        return
      }
    }

    // 404 for unmatched routes
    res.writeHead(404).end()
  })
}

export async function startDeliverServer(onDeliver, opts = {}) {
  const { port = 7882, host = '127.0.0.1', log = console.log } = opts

  const server = createDeliverServer(onDeliver)

  return new Promise((resolve, reject) => {
    server.listen(port, host, () => {
      log(`Deliver server listening on http://${host}:${port}/deliver`)
      resolve(server)
    })

    server.once('error', (err) => {
      if (err.code === 'EADDRINUSE') {
        log(`Port ${port} already in use, skipping deliver server`)
        resolve(null)
      } else {
        reject(err)
      }
    })
  })
}
