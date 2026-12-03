import request from './request.js'

// 市场资讯：request.js 已解 {code,message,data}，直接用 r.items / r.total，禁二次解包。

export function getMarketIntelMeta() {
  return request.get('/market-intel/meta')
}

export function getSyncStatus() {
  return request.get('/market-intel/sync/status')
}

export function runSync(payload) {
  return request.post('/market-intel/sync', payload || { mode: 'incremental' })
}

export function runRescreen(payload) {
  return request.post('/market-intel/sync/rescreen', payload || {})
}

export function listMarketIntel(params) {
  return request.get('/market-intel/items', { params })
}

export function getMarketIntel(id) {
  return request.get(`/market-intel/items/${encodeURIComponent(id)}`)
}

export function createMarketIntel(payload) {
  return request.post('/market-intel/items', payload)
}

export function updateMarketIntel(id, payload) {
  return request.patch(`/market-intel/items/${encodeURIComponent(id)}`, payload)
}

export function deleteMarketIntel(id) {
  return request.delete(`/market-intel/items/${encodeURIComponent(id)}`)
}
