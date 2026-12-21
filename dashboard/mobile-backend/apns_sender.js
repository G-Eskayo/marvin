import { createPrivateKey, sign } from 'crypto'
import { readFileSync } from 'fs'

// Reuse a provider token for 50 minutes: past Apple's 20-minute refresh floor, inside its 60-minute expiry.
export const TOKEN_REUSE_S = 50 * 60

export function createApnsSender(opts = {}) {
  const { keyId, teamId, bundleId, host, keyPath, readKey = readFileSync, transport = null, timeoutMs = 10000 } = opts

  if (!keyId || !teamId || !bundleId || !host) {
    throw new Error('keyId, teamId, bundleId, and host are required')
  }

  let cachedToken = null
  let cachedTokenExpiry = 0

  // Build a cached ES256 JWT provider token. Apple rejects a token issued over an hour ago (ExpiredProviderToken)
  // and refuses refreshes more often than every 20 minutes (TooManyProviderTokenUpdates), so it is reused for
  // TOKEN_REUSE_S and re-signed well inside the hour. A cache bound read on send, not a timer.
  function getToken() {
    const now = Date.now() / 1000
    if (cachedToken && cachedTokenExpiry > now) {
      return cachedToken
    }

    const keyContent = keyPath ? readKey(keyPath, 'utf-8') : ''
    const privateKey = createPrivateKey(keyContent)

    const header = Buffer.from(JSON.stringify({ alg: 'ES256', kid: keyId })).toString('base64url')
    const payload = Buffer.from(
      JSON.stringify({
        iss: teamId,
        iat: Math.floor(now),
        exp: Math.floor(now) + 3600
      })
    ).toString('base64url')

    const signingInput = `${header}.${payload}`
    const signature = sign('sha256', Buffer.from(signingInput), { key: privateKey, dsaEncoding: 'ieee-p1363' }).toString('base64url')
    cachedToken = `${signingInput}.${signature}`
    cachedTokenExpiry = Math.floor(now) + TOKEN_REUSE_S
    return cachedToken
  }

  // Validate device token format (should be 64 hex chars)
  function validateDeviceToken(token) {
    if (!token || typeof token !== 'string') return false
    return /^[0-9a-f]{64}$/i.test(token)
  }

  // Truncate title/body to reasonable limits for APNS
  function truncate(str, maxLen) {
    if (!str) return ''
    str = String(str)
    return str.length > maxLen ? str.slice(0, maxLen) : str
  }

  // Send a push notification via injectable transport (default: http/2)
  async function send(opts = {}) {
    const { deviceToken, title, body, collapseId } = opts

    if (!validateDeviceToken(deviceToken)) {
      throw new Error(`Invalid deviceToken: ${deviceToken}`)
    }

    const finalTitle = truncate(title, 200)
    const finalBody = truncate(body, 200)
    const token = getToken()

    // Build APNS payload (simplified)
    const payload = {
      aps: {
        alert: {
          title: finalTitle,
          body: finalBody
        }
      }
    }

    if (collapseId) {
      payload.aps['collapse-id'] = collapseId
    }

    // Use injected transport or default http/2
    let actualTransport = transport
    let closeSessionAfter = false
    if (!actualTransport) {
      const http2 = await import('http2')
      const urlHost = host.startsWith('https://') ? host : `https://${host}`
      actualTransport = http2.connect(urlHost)
      closeSessionAfter = true
    }

    return new Promise((resolve, reject) => {
      let settled = false
      const finish = (fn, value) => {
        if (settled) return
        settled = true
        clearTimeout(deadline)
        fn(value)
      }
      const sessionErrorHandler = (err) => {
        actualTransport.destroy()
        finish(reject, err)
      }
      // A stalled APNs (no response, no error) must not hang the fan-out or leak the session (#162 review)
      const deadline = setTimeout(() => {
        actualTransport.removeListener('error', sessionErrorHandler)
        try { req?.close?.() } catch {}
        if (closeSessionAfter) actualTransport.destroy()
        finish(reject, new Error(`APNS timeout after ${timeoutMs} ms`))
      }, timeoutMs)
      let req
      // Session-level errors (DNS, TLS, ECONNREFUSED, GOAWAY) emit on the session, not the stream
      actualTransport.once('error', sessionErrorHandler)

      const path = `/3/device/${deviceToken}`
      const headers = {
        authorization: `bearer ${token}`,
        'content-type': 'application/json',
        'apns-topic': bundleId,
        'apns-push-type': 'alert',
        'apns-priority': '10'
      }

      if (collapseId) {
        // Truncate to APNs limit of 64 bytes
        headers['apns-collapse-id'] = String(collapseId).slice(0, 64)
      }

      // Node's http2 client: request(headers) returns the stream; the status arrives in its 'response' event
      // and the body as the stream's own data. (It takes no response callback.)
      req = actualTransport.request({ ':path': path, ':method': 'POST', ...headers })
      let status = 0
      let data = ''
      req.on('response', (resHeaders) => { status = Number(resHeaders[':status']) })
      req.on('data', (chunk) => { data += chunk })
      req.on('end', () => {
        actualTransport.removeListener('error', sessionErrorHandler)
        if (closeSessionAfter) {
          actualTransport.close()
        }
        if (status === 200) {
          finish(resolve, 'sent')
          return
        }
        let reason = data
        try { reason = JSON.parse(data).reason || data } catch {}
        finish(reject, new Error(`APNS error (${status}): ${reason}`))
      })

      req.on('error', (err) => {
        actualTransport.removeListener('error', sessionErrorHandler)
        if (closeSessionAfter) {
          actualTransport.close()
        }
        finish(reject, err)
      })
      req.write(JSON.stringify(payload))
      req.end()
    })
  }

  return { send }
}
