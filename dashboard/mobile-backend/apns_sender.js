import { createPrivateKey, sign } from 'crypto'
import { readFileSync } from 'fs'

export function createApnsSender(opts = {}) {
  const { keyId, teamId, bundleId, host, keyPath, readKey = readFileSync, transport = null, timeoutMs = 10000 } = opts

  if (!keyId || !teamId || !bundleId || !host) {
    throw new Error('keyId, teamId, bundleId, and host are required')
  }

  let cachedToken = null
  let cachedTokenExpiry = 0

  // Build a cached ES256 JWT token (expires every hour)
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
    cachedTokenExpiry = Math.floor(now) + 3600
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

      req = actualTransport.request({ ':path': path, ':method': 'POST', ...headers }, (res) => {
        let data = ''
        res.on('data', (chunk) => { data += chunk })
        res.on('end', () => {
          actualTransport.removeListener('error', sessionErrorHandler)
          if (closeSessionAfter) {
            actualTransport.close()
          }
          try {
            const result = JSON.parse(data)
            if (res.statusCode === 200) {
              finish(resolve, 'sent')
            } else {
              finish(reject, new Error(`APNS error (${res.statusCode}): ${result.reason || data}`))
            }
          } catch {
            if (res.statusCode === 200) {
              finish(resolve, 'sent')
            } else {
              finish(reject, new Error(`APNS error (${res.statusCode}): ${data}`))
            }
          }
        })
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
