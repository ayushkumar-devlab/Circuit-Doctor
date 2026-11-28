import assert from 'node:assert/strict'
import test from 'node:test'
import { validateCircuitImageFile } from './validation.ts'

test('validateCircuitImageFile accepts valid PNG, JPEG, WEBP', () => {
  assert.deepEqual(
    validateCircuitImageFile({ name: 'synthetic.png', type: 'image/png', size: 2048 }),
    { valid: true }
  )
  assert.deepEqual(
    validateCircuitImageFile({ name: 'photo.jpg', type: 'image/jpeg', size: 4096 }),
    { valid: true }
  )
  assert.deepEqual(
    validateCircuitImageFile({ name: 'photo.webp', type: 'image/webp', size: 1024 }),
    { valid: true }
  )
})

test('validateCircuitImageFile rejects unsupported formats, empty, and oversized files', () => {
  const badFmt = validateCircuitImageFile({
    name: 'bad.bmp',
    type: 'image/bmp',
    size: 1024,
  })
  assert.equal(badFmt.valid, false)
  assert.match(badFmt.error || '', /Unsupported image format/)

  const empty = validateCircuitImageFile({
    name: 'empty.png',
    type: 'image/png',
    size: 0,
  })
  assert.equal(empty.valid, false)

  const big = validateCircuitImageFile({
    name: 'huge.png',
    type: 'image/png',
    size: 11 * 1024 * 1024,
  })
  assert.equal(big.valid, false)
  assert.match(big.error || '', /10 MB/)
})
