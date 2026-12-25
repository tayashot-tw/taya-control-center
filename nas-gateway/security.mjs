export function isAdmin(user) {
  return user?.active === true && Array.isArray(user.roles) && user.roles.some(r => r?.name === 'administrator');
}
export function sameOrigin(requestOrigin, configuredOrigin) {
  return typeof requestOrigin === 'string' && requestOrigin === configuredOrigin;
}
export function normalizeRouter(input) {
  if (!input || typeof input !== 'object' || !Number.isFinite(input.uptime) || input.uptime < 0) throw Error('Invalid router sample');
  const out = { uptime: input.uptime };
  for (const key of ['memoryTotalKiB', 'memoryAvailableKiB', 'unreclaimableKiB', 'fileHandles', 'load1', 'load5', 'load15']) {
    if (input[key] !== undefined) {
      if (!Number.isFinite(input[key]) || input[key] < 0) throw Error('Invalid metric');
      out[key] = input[key];
    }
  }
  return out;
}
export function freshness(at, now = Date.now()) {
  return !Number.isFinite(at) ? 'not_connected' : now - at > 150000 ? 'stale' : 'fresh';
}
