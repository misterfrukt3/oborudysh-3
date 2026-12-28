/** Authenticated synthetic fixtures. Only the ephemeral loopback test server is allowed. */
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const api = '/api/v3/'

export async function actor(alias) {
  async function send(path, body, session, method) {
    const response = await fetch(site.origin + path, {
      method: method || (body ? 'POST' : 'GET'),
      redirect: 'error',
      headers: {
        Origin: site.origin,
        'Content-Type': 'application/json',
        ...(session
          ? {
              Authorization: 'Bearer ' + session.token,
              'X-CSRF-Token': session.csrf,
              'Idempotency-Key': randomUUID(),
            }
          : {}),
      },
      body: body && JSON.stringify(body),
    })
    assert.equal(response.status, 200, path)
    return response.json()
  }
  const { initData } = await send('/local/launch', { actor: alias })
  const session = await send(api + 'session', { initData, transport: 'memory' })
  return (path, body, method) => send(api + path, body, session, method)
}
