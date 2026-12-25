/**
 * A random version 4 UUID, for idempotency keys. `crypto.randomUUID` exists only in a secure
 * context, so it is missing when the app is opened over plain http from another computer.
 * `crypto.getRandomValues` is there either way.
 */
export function randomId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return hex.replace(/^(.{8})(.{4})(.{4})(.{4})/, '$1-$2-$3-$4-')
}
